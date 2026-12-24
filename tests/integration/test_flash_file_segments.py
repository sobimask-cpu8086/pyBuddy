"""Tests for FlashFileSegmentsMixin (flash_file) composition and backend wiring."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from McuBuddy.backends.probe.flash_file import FlashFileSegmentsMixin
from McuBuddy.backends.probe.jlink_backend import JLinkProbeBackend
from McuBuddy.errors import BackendUnavailableError
from McuBuddy.firmware_segments import FirmwareSegment


def _pack_phdr(offset: int, addr: int, filesz: int) -> bytes:
    return struct.pack("<8I", 1, offset, addr, addr, filesz, filesz, 5, 0x1000)


def _pack_ehdr(phnum: int) -> bytes:
    return struct.pack(
        "<4sBBBBB7xHHIIIIIHHHHHH",
        b"\x7fELF",
        1,
        1,
        1,
        0,
        0,
        2,
        0x28,
        1,
        0x08020001,
        52,
        0,
        0,
        52,
        32,
        phnum,
        40,
        0,
        0,
    )


def _elf_two_segments(data1: bytes, addr1: int, data2: bytes, addr2: int) -> bytes:
    offset1 = 52 + 32 * 2
    offset2 = offset1 + len(data1)
    return (
        _pack_ehdr(2)
        + _pack_phdr(offset1, addr1, len(data1))
        + _pack_phdr(offset2, addr2, len(data2))
        + data1
        + data2
    )


class _FakeSegmentBackend(FlashFileSegmentsMixin):
    """Minimal backend exposing only the primitives the mixin composes."""

    def __init__(
        self,
        *,
        program_fail_at: int | None = None,
        verify_fail_at: int | None = None,
    ) -> None:
        self.erased: list[tuple[int | None, int | None, bool]] = []
        self.programmed: list[tuple[int, bytes]] = []
        self.verified: list[tuple[int, bytes]] = []
        self.reset_count = 0
        self._program_fail_at = program_fail_at
        self._verify_fail_at = verify_fail_at

    def erase_flash(
        self,
        start_address: int | None = None,
        end_address: int | None = None,
        chip_erase: bool = False,
    ) -> dict:
        self.erased.append((start_address, end_address, chip_erase))
        return {"status": "ok", "summary": "erased"}

    def program_flash(self, address: int, data: bytes, verify: bool = True) -> dict:
        if self._program_fail_at == address:
            return {"status": "error", "summary": "program failed"}
        self.programmed.append((address, data))
        return {"status": "ok", "summary": "programmed"}

    def verify_flash(self, address: int, data: bytes) -> dict:
        self.verified.append((address, data))
        if self._verify_fail_at == address:
            return {"status": "error", "summary": "Flash verification failed.", "match": False}
        return {"status": "ok", "summary": "verified", "match": True}

    def reset(self, halt: bool = False) -> dict:
        self.reset_count += 1
        return {"status": "ok", "summary": "reset"}


def test_flash_file_elf_merges_adjacent_segments_into_one_erase(tmp_path: Path) -> None:
    elf_path = tmp_path / "app.out"
    elf_path.write_bytes(_elf_two_segments(b"\x01\x02\x03\x04", 0x08020000, b"\xAA\xBB", 0x08020004))
    backend = _FakeSegmentBackend()

    result = backend.flash_file(str(elf_path), address=None)

    assert result["status"] == "ok"
    assert backend.erased == [(0x08020000, 0x08020006, False)]
    assert backend.programmed == [
        (0x08020000, b"\x01\x02\x03\x04"),
        (0x08020004, b"\xAA\xBB"),
    ]
    assert [address for address, _ in backend.verified] == [0x08020000, 0x08020004]
    assert backend.reset_count == 1
    assert result["segment_count"] == 2
    assert result["total_size"] == 6
    assert result["verified"] is True


def test_flash_file_elf_gap_produces_one_erase_per_range(tmp_path: Path) -> None:
    elf_path = tmp_path / "app.out"
    elf_path.write_bytes(_elf_two_segments(b"\x01\x02", 0x08020000, b"\xAA\xBB", 0x08021000))
    backend = _FakeSegmentBackend()

    result = backend.flash_file(str(elf_path), address=None)

    assert result["status"] == "ok"
    assert backend.erased == [
        (0x08020000, 0x08020002, False),
        (0x08021000, 0x08021002, False),
    ]


def test_flash_file_chip_erase_runs_once(tmp_path: Path) -> None:
    elf_path = tmp_path / "app.out"
    elf_path.write_bytes(_elf_two_segments(b"\x01", 0x08020000, b"\x02", 0x08021000))
    backend = _FakeSegmentBackend()

    result = backend.flash_file(str(elf_path), address=None, erase_mode="chip")

    assert result["status"] == "ok"
    assert backend.erased == [(None, None, True)]
    assert len(backend.programmed) == 2


def test_flash_file_elf_ignores_address_argument(tmp_path: Path) -> None:
    elf_path = tmp_path / "app.out"
    elf_path.write_bytes(_elf_two_segments(b"\x01", 0x08020000, b"\x02", 0x08020001))
    backend = _FakeSegmentBackend()

    result = backend.flash_file(str(elf_path), address=0xDEADBEEF)

    assert result["status"] == "ok"
    assert backend.programmed[0][0] == 0x08020000
    assert "ignored" in result["summary"]


def test_flash_file_bin_uses_address(tmp_path: Path) -> None:
    bin_path = tmp_path / "app.bin"
    bin_path.write_bytes(b"\x01\x02")
    backend = _FakeSegmentBackend()

    result = backend.flash_file(str(bin_path), address=0x08020000)

    assert result["status"] == "ok"
    assert backend.erased == [(0x08020000, 0x08020002, False)]
    assert backend.programmed == [(0x08020000, b"\x01\x02")]
    assert result["image_format"] == "bin"


def test_flash_file_bin_without_address_raises(tmp_path: Path) -> None:
    bin_path = tmp_path / "app.bin"
    bin_path.write_bytes(b"\x01\x02")
    backend = _FakeSegmentBackend()

    with pytest.raises(ValueError, match="address is required"):
        backend.flash_file(str(bin_path), address=None)


def test_flash_file_verify_failure_stops_before_reset(tmp_path: Path) -> None:
    elf_path = tmp_path / "app.out"
    elf_path.write_bytes(_elf_two_segments(b"\x01", 0x08020000, b"\x02", 0x08020001))
    backend = _FakeSegmentBackend(verify_fail_at=0x08020001)

    result = backend.flash_file(str(elf_path), address=None)

    assert result["status"] == "error"
    assert result["failed_stage"] == "verify"
    assert backend.reset_count == 0


def test_flash_file_program_failure_reports_stage(tmp_path: Path) -> None:
    elf_path = tmp_path / "app.out"
    elf_path.write_bytes(_elf_two_segments(b"\x01", 0x08020000, b"\x02", 0x08020001))
    backend = _FakeSegmentBackend(program_fail_at=0x08020001)

    result = backend.flash_file(str(elf_path), address=None)

    assert result["status"] == "error"
    assert result["failed_stage"] == "program"
    assert backend.reset_count == 0


def test_flash_file_rejects_unknown_erase_mode(tmp_path: Path) -> None:
    backend = _FakeSegmentBackend()

    with pytest.raises(ValueError, match="erase_mode"):
        backend.flash_file("whatever.bin", address=0x08020000, erase_mode="magic")


class _FakeJLink:
    def __init__(self) -> None:
        self.halt_count = 0
        self.writes: list[tuple[int, bytes]] = []

    def reset(self, halt: bool = False) -> None:
        return None

    def halted(self) -> bool:
        return False

    def halt(self) -> None:
        self.halt_count += 1

    def flash_write(self, address: int, data: list[int]) -> None:
        self.writes.append((address, bytes(data)))

    def memory_read8(self, address: int, size: int) -> list[int]:
        for base, payload in reversed(self.writes):
            if base <= address and address + size <= base + len(payload):
                return list(payload[address - base : address - base + size])
        return [0xFF] * size


def test_jlink_backend_flash_file_wiring(tmp_path: Path) -> None:
    elf_path = tmp_path / "app.out"
    elf_path.write_bytes(_elf_two_segments(b"\x01\x02\x03\x04", 0x08020000, b"\xAA\xBB", 0x08020004))
    backend = JLinkProbeBackend()
    fake = _FakeJLink()
    backend._connected = True
    backend._jlink = fake  # type: ignore[assignment]

    result = backend.flash_file(str(elf_path), address=None)

    assert result["status"] == "ok"
    assert result["verified"] is True
    # One merged erase via flash_write(0xFF), then per-segment program writes.
    assert fake.writes[0][0] == 0x08020000
    assert fake.writes[0][1] == b"\xFF" * 6
    assert fake.writes[-2][1] == b"\x01\x02\x03\x04"
    assert fake.writes[-1][1] == b"\xAA\xBB"


def test_jlink_backend_flash_file_requires_connection(tmp_path: Path) -> None:
    elf_path = tmp_path / "app.out"
    elf_path.write_bytes(_elf_two_segments(b"\x01", 0x08020000, b"\x02", 0x08020001))
    backend = JLinkProbeBackend()

    # Consistent with other jlink methods: connection errors raise and the
    # MCP execution layer converts them into structured error results.
    with pytest.raises(BackendUnavailableError):
        backend.flash_file(str(elf_path), address=None)


def test_jlink_backend_flash_file_halts_free_running_target(tmp_path: Path) -> None:
    """J-Link DLL flash ops fail on a free-running target ('Unspecified
    error'); flash_file must halt before erasing/programming."""
    elf_path = tmp_path / "app.out"
    elf_path.write_bytes(_elf_two_segments(b"\x01", 0x08020000, b"\x02", 0x08020001))
    backend = JLinkProbeBackend()
    fake = _FakeJLink()  # halted() returns False
    backend._connected = True
    backend._jlink = fake  # type: ignore[assignment]

    result = backend.flash_file(str(elf_path), address=None)

    assert result["status"] == "ok"
    assert fake.halt_count >= 1


def test_pyocd_backend_declares_flash_file_mixin() -> None:
    from McuBuddy.backends.probe.pyocd_backend import PyOcdProbeBackend

    assert issubclass(PyOcdProbeBackend, FlashFileSegmentsMixin)
    assert callable(getattr(PyOcdProbeBackend, "flash_file", None))
