from __future__ import annotations

import struct
from types import SimpleNamespace

from McuBuddy.backends.probe.pyocd_backend import PyOcdProbeBackend
from McuBuddy.backends.probe.base import ProbeCapability
from McuBuddy.config import RuntimeConfig
from McuBuddy.tools import probe as probe_tools
from McuBuddy.tools.probe import erase_flash, program_flash, verify_flash


def _tiny_elf(payload: bytes, paddr: int = 0x08020000) -> bytes:
    """Minimal ELF32 image with one PT_LOAD segment carrying payload."""
    ehdr = struct.pack(
        "<4sBBBBB7xHHIIIIIHHHHHH",
        b"\x7fELF", 1, 1, 1, 0, 0,
        2, 0x28, 1, 0x08020001, 52, 0, 0, 52, 32, 1, 40, 0, 0,
    )
    phdr = struct.pack("<8I", 1, 84, paddr, paddr, len(payload), len(payload), 5, 0x1000)
    return ehdr + phdr + payload


class _FakeFlash:
    class Operation:
        ERASE = "erase"
        PROGRAM = "program"

    def __init__(self) -> None:
        self.init_calls: list[tuple[str, int | None]] = []
        self.uninit_calls = 0
        self.erase_all_calls = 0
        self.erase_sector_calls: list[int] = []
        self.program_page_calls: list[tuple[int, bytes]] = []

    def init(self, operation, address=None, clock=0, reset=False) -> None:
        self.init_calls.append((operation, address))

    def uninit(self) -> None:
        self.uninit_calls += 1

    def cleanup(self) -> None:
        self.uninit_calls += 1

    def erase_all(self) -> None:
        self.erase_all_calls += 1

    def erase_sector(self, address: int) -> None:
        self.erase_sector_calls.append(address)

    def get_sector_info(self, address: int):
        return SimpleNamespace(size=0x100, base_addr=address & ~0xFF)

    def get_page_info(self, address: int):
        return SimpleNamespace(size=0x100, base_addr=address & ~0xFF)

    def program_page(self, address: int, data: bytes) -> None:
        self.program_page_calls.append((address, bytes(data)))


class _FakeTarget:
    def __init__(self, flash: _FakeFlash) -> None:
        self.flash = flash
        self.reset_calls = 0

    def reset(self) -> None:
        self.reset_calls += 1


def test_backend_flash_image_erases_programs_verifies_then_resets() -> None:
    flash = _FakeFlash()
    target = _FakeTarget(flash)
    backend = PyOcdProbeBackend()
    backend._target = target
    backend.read_memory = lambda address, size: b"\x01\x02\x03"

    flash_image = getattr(backend, "flash_image", None)
    assert callable(flash_image), "probe backend must expose the high-level flash_image transaction"

    result = flash_image(
        address=0x08000080,
        data=b"\x01\x02\x03",
        erase_mode="sector",
        verify=True,
        reset_after=True,
    )

    assert result["status"] == "ok"
    assert result["erased"] is True
    assert result["verified"] is True
    assert result["reset"] is True
    assert flash.init_calls == [("erase", 0x08000000), ("program", 0x08000080)]
    assert flash.erase_sector_calls == [0x08000000]
    assert flash.program_page_calls == [(0x08000080, b"\x01\x02\x03")]
    assert target.reset_calls == 1


def test_backend_flash_image_does_not_program_across_page_boundaries() -> None:
    flash = _FakeFlash()
    backend = PyOcdProbeBackend()
    backend._target = _FakeTarget(flash)
    payload = bytes(index & 0xFF for index in range(0x180))

    result = backend.flash_image(
        address=0x08000080,
        data=payload,
        erase_mode="sector",
        verify=False,
        reset_after=False,
    )

    assert result["status"] == "ok"
    assert flash.program_page_calls == [
        (0x08000080, payload[:0x80]),
        (0x08000100, payload[0x80:]),
    ]


def test_backend_flash_image_does_not_reset_after_verification_mismatch() -> None:
    flash = _FakeFlash()
    target = _FakeTarget(flash)
    backend = PyOcdProbeBackend()
    backend._target = target
    backend.read_memory = lambda address, size: b"\xff" * size

    result = backend.flash_image(
        address=0x08000000,
        data=b"\x01\x02",
        erase_mode="sector",
        verify=True,
        reset_after=True,
    )

    assert result["status"] == "error"
    assert result["stage"] == "verify"
    assert result["erased"] is True
    assert result["programmed"] is True
    assert result["verified"] is False
    assert result["reset"] is False
    assert target.reset_calls == 0


def test_backend_flash_image_reports_partial_sector_erase_truthfully() -> None:
    class _FailingFlash(_FakeFlash):
        def erase_sector(self, address: int) -> None:
            if self.erase_sector_calls:
                raise RuntimeError("erase failed")
            super().erase_sector(address)

    flash = _FailingFlash()
    backend = PyOcdProbeBackend()
    backend._target = _FakeTarget(flash)

    result = backend.flash_image(
        address=0x08000000,
        data=b"\xaa" * 0x180,
        erase_mode="sector",
        verify=False,
        reset_after=False,
    )

    assert result["status"] == "error"
    assert result["stage"] == "erase"
    assert result["erased"] is False
    assert result["erase_state"] == "partial"
    assert result["erased_sector_count"] == 1
    assert result["program_state"] == "not_started"


def test_backend_flash_image_reports_cleanup_failure() -> None:
    class _CleanupFailingFlash(_FakeFlash):
        def cleanup(self) -> None:
            raise RuntimeError("cleanup failed")

    flash = _CleanupFailingFlash()
    backend = PyOcdProbeBackend()
    backend._target = _FakeTarget(flash)

    result = backend.flash_image(
        address=0x08000000,
        data=b"\xaa",
        erase_mode="sector",
        verify=False,
        reset_after=False,
    )

    assert result["status"] == "error"
    assert result["stage"] == "erase_cleanup"
    assert result["erased"] is True
    assert result["erase_state"] == "complete"
    assert result["program_state"] == "not_started"


def test_flash_image_tool_reads_only_an_allowed_confirmed_file(tmp_path) -> None:
    firmware = tmp_path / "firmware.bin"
    firmware.write_bytes(b"\xaa\x55")
    calls: list[dict] = []
    probe = SimpleNamespace(flash_image=lambda **kwargs: calls.append(kwargs) or {"status": "ok"})
    config = RuntimeConfig()
    config.flash.allow_erase = True
    config.flash.allow_program = True
    config.security.allowed_file_paths = [str(tmp_path)]
    session = SimpleNamespace(services=SimpleNamespace(probe=probe), config=config)

    flash_image = getattr(probe_tools, "flash_image", None)
    assert callable(flash_image), "probe tools must expose flash_image"

    result = flash_image(
        session,
        path=str(firmware),
        address=0x08000000,
        confirm=True,
    )

    assert result["status"] == "ok"
    assert calls == [
        {
            "address": 0x08000000,
            "data": b"\xaa\x55",
            "erase_mode": "sector",
            "verify": True,
            "reset_after": True,
        }
    ]
    assert result["path"] == str(firmware.resolve())
    assert result["size"] == 2


def test_flash_image_tool_blocks_before_reading_or_touching_probe(tmp_path) -> None:
    outside = tmp_path / "outside" / "firmware.bin"
    outside.parent.mkdir()
    outside.write_bytes(b"\xaa")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    calls: list[dict] = []
    probe = SimpleNamespace(flash_image=lambda **kwargs: calls.append(kwargs))
    config = RuntimeConfig()
    config.flash.allow_erase = True
    config.flash.allow_program = True
    config.security.allowed_file_paths = [str(allowed)]
    session = SimpleNamespace(services=SimpleNamespace(probe=probe), config=config)

    flash_image = getattr(probe_tools, "flash_image", None)
    assert callable(flash_image), "probe tools must expose flash_image"

    confirmation_result = flash_image(session, path=str(outside), address=0x08000000)
    path_result = flash_image(
        session,
        path=str(outside),
        address=0x08000000,
        confirm=True,
    )

    assert confirmation_result["safety"]["requires_confirmation"] is True
    assert path_result["security"]["guard"] == "security.allowed_file_paths"
    assert calls == []


def test_flash_image_tool_reports_unsupported_backend_before_reading_file(tmp_path) -> None:
    firmware = tmp_path / "firmware.bin"
    firmware.write_bytes(b"\xaa")
    probe = SimpleNamespace(capabilities=frozenset({ProbeCapability.FLASH}))
    config = RuntimeConfig()
    config.flash.allow_erase = True
    config.flash.allow_program = True
    config.probe.backend = "jlink"
    session = SimpleNamespace(services=SimpleNamespace(probe=probe), config=config)

    result = probe_tools.flash_image(
        session,
        path=str(firmware),
        address=0x08000000,
        confirm=True,
    )

    assert result["status"] == "error"
    assert result["required_capability"] == "flash-image"
    assert result["backend"] == "jlink"


def test_flash_image_tool_guards_elf_payload_not_file_size(tmp_path) -> None:
    """ELF files carry debug info: the size guard must apply to loadable
    bytes, not the file size (a 23MB IAR .out may flash <1MB)."""
    firmware = tmp_path / "firmware.out"
    payload = b"\x11\x22\x33\x44"
    firmware.write_bytes(_tiny_elf(payload) + b"\x00" * 200)  # file size > payload
    calls: list[dict] = []
    probe = SimpleNamespace(
        capabilities=frozenset({ProbeCapability.FLASH_IMAGE}),
        flash_file=lambda path, **kwargs: calls.append({"path": path, **kwargs})
        or {"status": "ok"},
    )
    config = RuntimeConfig()
    config.flash.allow_erase = True
    config.flash.allow_program = True
    config.flash.max_binary_size = 100  # file (272B) exceeds it; payload (4B) does not
    config.security.allowed_file_paths = [str(tmp_path)]
    session = SimpleNamespace(services=SimpleNamespace(probe=probe), config=config)

    result = probe_tools.flash_image(session, path=str(firmware), address=None, confirm=True)

    assert result["status"] == "ok"
    assert calls[0]["address"] is None
    assert result["size"] == len(_tiny_elf(payload)) + 200


def test_flash_image_tool_still_guards_bin_by_file_size(tmp_path) -> None:
    firmware = tmp_path / "firmware.bin"
    firmware.write_bytes(b"\x00" * 200)
    probe = SimpleNamespace(
        capabilities=frozenset({ProbeCapability.FLASH_IMAGE}),
        flash_file=lambda path, **kwargs: {"status": "ok"},
    )
    config = RuntimeConfig()
    config.flash.allow_erase = True
    config.flash.allow_program = True
    config.flash.max_binary_size = 100
    config.security.allowed_file_paths = [str(tmp_path)]
    session = SimpleNamespace(services=SimpleNamespace(probe=probe), config=config)

    result = probe_tools.flash_image(
        session, path=str(firmware), address=0x08020000, confirm=True
    )

    assert result["status"] == "error"
    assert result["security"]["guard"] == "flash.max_binary_size"


def test_backend_chip_erase_calls_flash_erase_all() -> None:
    flash = _FakeFlash()
    backend = PyOcdProbeBackend()
    backend._target = _FakeTarget(flash)

    result = backend.erase_flash(chip_erase=True)

    assert result["status"] == "ok"
    assert flash.init_calls == [("erase", None)]
    assert flash.erase_all_calls == 1
    assert flash.uninit_calls == 1


def test_backend_range_erase_walks_sectors() -> None:
    flash = _FakeFlash()
    backend = PyOcdProbeBackend()
    backend._target = _FakeTarget(flash)

    result = backend.erase_flash(start_address=0x08000000, end_address=0x08000200)

    assert result["status"] == "ok"
    assert flash.init_calls == [("erase", 0x08000000)]
    assert flash.erase_sector_calls == [0x08000000, 0x08000100]
    assert flash.uninit_calls == 1


def test_program_flash_converts_list_and_verifies() -> None:
    probe = SimpleNamespace(
        program_flash=lambda address, data, verify: {
            "status": "ok",
            "summary": "ok",
            "address": hex(address),
            "size": len(data),
            "verify": verify,
            "payload": data,
        }
    )
    session = SimpleNamespace(services=SimpleNamespace(probe=probe))

    result = program_flash(
        session,
        address=0x08000000,
        data=[1, 2, 3],
        verify=True,
        confirm=True,
    )

    assert result["status"] == "ok"
    assert result["payload"] == b"\x01\x02\x03"


def test_erase_flash_requires_confirmation_before_touching_probe() -> None:
    probe = SimpleNamespace(
        calls=[],
        erase_flash=lambda **kwargs: probe.calls.append(kwargs),
    )
    session = SimpleNamespace(services=SimpleNamespace(probe=probe))

    result = erase_flash(session, chip_erase=True)

    assert result["status"] == "error"
    assert result["safety"]["requires_confirmation"] is True
    assert probe.calls == []


def test_program_flash_requires_confirmation_before_touching_probe() -> None:
    probe = SimpleNamespace(
        calls=[],
        program_flash=lambda **kwargs: probe.calls.append(kwargs),
    )
    session = SimpleNamespace(services=SimpleNamespace(probe=probe))

    result = program_flash(session, address=0x08000000, data=[1, 2, 3])

    assert result["status"] == "error"
    assert result["safety"]["requires_confirmation"] is True
    assert probe.calls == []


def test_verify_flash_reports_first_mismatch() -> None:
    flash = _FakeFlash()
    backend = PyOcdProbeBackend()
    backend._target = _FakeTarget(flash)
    backend.read_memory = lambda address, size: b"\x01\xff\x03"

    result = backend.verify_flash(0x08000000, b"\x01\x02\x03")

    assert result["status"] == "error"
    assert result["match"] is False
    assert result["mismatch_count"] == 1
    assert result["first_mismatch_address"] == hex(0x08000001)


def test_verify_flash_tool_converts_list_input() -> None:
    probe = SimpleNamespace(
        verify_flash=lambda address, data: {
            "status": "ok",
            "summary": "verified",
            "address": hex(address),
            "size": len(data),
            "match": True,
            "payload": data,
        }
    )
    session = SimpleNamespace(services=SimpleNamespace(probe=probe))

    result = verify_flash(session, address=0x08000000, data=[0xAA, 0x55])

    assert result["status"] == "ok"
    assert result["payload"] == b"\xaa\x55"


def _flash_image_session(tmp_path, config: RuntimeConfig) -> SimpleNamespace:
    firmware = tmp_path / "firmware.bin"
    firmware.write_bytes(b"\xaa\x55")
    probe = SimpleNamespace(
        capabilities=frozenset({ProbeCapability.FLASH_IMAGE}),
        flash_file=lambda path, **kwargs: {"status": "ok"},
    )
    config.flash.allow_erase = True
    config.flash.allow_program = True
    config.security.allowed_file_paths = [str(tmp_path)]
    return SimpleNamespace(services=SimpleNamespace(probe=probe), config=config), firmware


def test_flash_image_cross_check_warns_on_foreign_image(tmp_path) -> None:
    session, firmware = _flash_image_session(tmp_path, RuntimeConfig())
    other_elf = tmp_path / "other.out"
    other_elf.write_bytes(b"\x00" * 8)
    session.config.elf.path = str(other_elf)
    session.config.build.project_path = str(tmp_path / "proj.ewp")

    result = probe_tools.flash_image(
        session, path=str(firmware), address=0x08020000, confirm=True
    )

    assert result["status"] == "ok"
    cross = result["cross_check"]
    assert cross["matches_session_elf"] is False
    assert cross["under_project_dir"] is True
    assert any("differs from the session debug ELF" in w for w in cross["warnings"])


def test_flash_image_cross_check_passes_for_session_elf(tmp_path) -> None:
    project_dir = tmp_path / "proj"
    project_dir.mkdir()
    session, firmware = _flash_image_session(tmp_path, RuntimeConfig())
    # rebuild the firmware inside the project dir for the full-pass case
    firmware = project_dir / "firmware.bin"
    firmware.write_bytes(b"\xaa\x55")
    session.config.elf.path = str(firmware)
    session.config.build.project_path = str(project_dir / "proj.ewp")

    result = probe_tools.flash_image(
        session, path=str(firmware), address=0x08020000, confirm=True
    )

    assert result["status"] == "ok"
    assert result["cross_check"] == {
        "matches_session_elf": True,
        "under_project_dir": True,
        "warnings": [],
    }


def test_flash_image_cross_check_notes_missing_session_elf(tmp_path) -> None:
    session, firmware = _flash_image_session(tmp_path, RuntimeConfig())
    session.config.build.project_path = str(tmp_path / "proj.ewp")

    result = probe_tools.flash_image(
        session, path=str(firmware), address=0x08020000, confirm=True
    )

    assert result["status"] == "ok"
    cross = result["cross_check"]
    assert cross["matches_session_elf"] is False
    assert any("No debug ELF configured" in w for w in cross["warnings"])


def test_flash_image_cross_check_warns_outside_project(tmp_path) -> None:
    session, firmware = _flash_image_session(tmp_path, RuntimeConfig())
    session.config.elf.path = str(firmware)
    session.config.build.project_path = str(tmp_path / "proj" / "proj.ewp")

    result = probe_tools.flash_image(
        session, path=str(firmware), address=0x08020000, confirm=True
    )

    assert result["status"] == "ok"
    cross = result["cross_check"]
    assert cross["matches_session_elf"] is True
    assert cross["under_project_dir"] is False
    assert any("outside the configured project directory" in w for w in cross["warnings"])
