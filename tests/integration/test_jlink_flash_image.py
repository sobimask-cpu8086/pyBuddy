"""Tests for JLinkProbeBackend.flash_image composition."""

from __future__ import annotations

import pytest

from McuBuddy.backends.probe.jlink_backend import JLinkProbeBackend


class _FakeJLink:
    def __init__(self) -> None:
        self.erased_chip = False
        self.halt_count = 0
        self.writes: list[tuple[int, bytes]] = []

    def erase(self) -> None:
        self.erased_chip = True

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


def _make_backend() -> tuple[JLinkProbeBackend, _FakeJLink]:
    backend = JLinkProbeBackend()
    fake = _FakeJLink()
    backend._connected = True
    backend._jlink = fake  # type: ignore[assignment]
    return backend, fake


def test_flash_image_sector_mode_composes_erase_program_verify_reset() -> None:
    backend, fake = _make_backend()
    data = b"\x01\x02\x03\x04"

    result = backend.flash_image(address=0x08020000, data=data)

    assert result["status"] == "ok"
    assert fake.writes[-1][0] == 0x08020000
    assert fake.writes[-1][1] == data
    assert "erase" in result["summary"]
    assert result["verified"] is True


def test_flash_image_chip_erase_mode() -> None:
    backend, fake = _make_backend()

    result = backend.flash_image(address=0x08000000, data=b"\xAA\xBB", erase_mode="chip")

    assert result["status"] == "ok"
    assert fake.erased_chip is True
    assert result["erase_mode"] == "chip"


def test_flash_image_verify_failure_returns_error() -> None:
    backend, fake = _make_backend()

    class _BrokenRead(_FakeJLink):
        def memory_read8(self, address: int, size: int) -> list[int]:
            return [0xFF] * size

    backend._jlink = _BrokenRead()  # type: ignore[assignment]

    result = backend.flash_image(address=0x08020000, data=b"\x01\x02")

    assert result["status"] == "error"
    assert "verification failed" in result["summary"].lower()


def test_flash_image_rejects_empty_data() -> None:
    backend, _ = _make_backend()

    result = backend.flash_image(address=0x08000000, data=b"")

    assert result["status"] == "error"
    assert "empty" in result["summary"]


def test_flash_image_rejects_unknown_erase_mode() -> None:
    backend, _ = _make_backend()

    result = backend.flash_image(address=0x08000000, data=b"\x01", erase_mode="magic")

    assert result["status"] == "error"
    assert "erase_mode" in result["summary"]


def test_flash_image_requires_connection() -> None:
    from McuBuddy.errors import BackendUnavailableError

    backend = JLinkProbeBackend()

    # Consistent with other jlink methods: connection errors raise and the
    # MCP execution layer converts them into structured error results.
    with pytest.raises(BackendUnavailableError, match="not connected"):
        backend.flash_image(address=0x08000000, data=b"\x01")
