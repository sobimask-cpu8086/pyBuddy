from __future__ import annotations

from pathlib import Path
from typing import Literal

from ...backends.probe.base import ProbeCapability, probe_supports
from ...firmware_segments import (
    BIN_ADDRESS_REQUIRED_MESSAGE,
    detect_firmware_format,
    load_firmware_image,
)
from ...session import SessionState
from ...security_guards import (
    ensure_flash_erase_allowed,
    ensure_flash_payload_size_allowed,
    ensure_flash_program_allowed,
    ensure_file_allowed,
    ensure_file_size_allowed,
    runtime_config_for,
)
from ...tool_safety import require_tool_confirmation


def erase_flash(
    session: SessionState,
    start_address: int | None = None,
    end_address: int | None = None,
    chip_erase: bool = False,
    confirm: bool = False,
) -> dict:
    if blocked := require_tool_confirmation("erase_flash", confirm):
        return blocked
    if blocked := ensure_flash_erase_allowed(runtime_config_for(session)):
        return blocked
    try:
        return session.services.probe.erase_flash(
            start_address=start_address,
            end_address=end_address,
            chip_erase=chip_erase,
        )
    except Exception as e:
        return {
            "status": "error",
            "summary": str(e),
        }


def program_flash(
    session: SessionState,
    address: int,
    data: list[int] | bytes,
    verify: bool = True,
    confirm: bool = False,
) -> dict:
    if blocked := require_tool_confirmation("program_flash", confirm):
        return blocked
    try:
        payload = bytes(data) if not isinstance(data, bytes) else data
        if blocked := ensure_flash_program_allowed(runtime_config_for(session), len(payload)):
            return blocked
        return session.services.probe.program_flash(address=address, data=payload, verify=verify)
    except Exception as e:
        return {
            "status": "error",
            "summary": str(e),
        }


def _flash_cross_check(session: SessionState, image_path: Path) -> dict:
    """Advisory consistency checks for the image about to be flashed.

    The debug tool legitimately flashes images that differ from the
    session ELF (bootloaders, test images), so mismatches are reported
    as warnings and never block the operation.
    """
    config = session.config
    warnings: list[str] = []

    session_elf = config.elf.path
    matches_session_elf = False
    if session_elf:
        try:
            matches_session_elf = Path(session_elf).expanduser().resolve() == image_path
        except OSError:
            matches_session_elf = False
        if not matches_session_elf:
            warnings.append(
                f"Image differs from the session debug ELF ({session_elf})."
            )
    else:
        warnings.append(
            "No debug ELF configured for this session; cannot cross-check "
            "the image identity (call configure_elf)."
        )

    project_path = config.build.project_path
    under_project_dir = False
    if project_path:
        project_dir = Path(project_path).expanduser().resolve().parent
        try:
            under_project_dir = image_path.is_relative_to(project_dir)
        except (OSError, ValueError):
            under_project_dir = False
        if not under_project_dir:
            warnings.append(
                f"Image is outside the configured project directory ({project_dir})."
            )

    return {
        "matches_session_elf": matches_session_elf,
        "under_project_dir": under_project_dir,
        "warnings": warnings,
    }


def flash_image(
    session: SessionState,
    path: str,
    address: int | None = None,
    erase_mode: Literal["sector", "chip"] = "sector",
    verify: bool = True,
    reset_after: bool = True,
    confirm: bool = False,
) -> dict:
    """Safely flash an image file: one erase pass, per-segment program, verify, reset.

    General rule: for an ELF-family image (.elf/.axf/.out), load addresses come
    from the image's program headers (p_paddr LMA) and `address` is ignored.
    For a raw .bin, `address` is REQUIRED and must be the project's link base
    address (e.g. the vector-table address from the project's linker
    configuration) — the tool cannot guess it. Intel HEX (.hex) is not
    supported yet.
    """
    if blocked := require_tool_confirmation("flash_image", confirm):
        return blocked

    config = runtime_config_for(session)
    if blocked := ensure_flash_erase_allowed(config):
        return blocked
    if not probe_supports(session.services.probe, ProbeCapability.FLASH_IMAGE):
        return {
            "status": "error",
            "summary": "The configured probe backend does not support transactional image flashing.",
            "required_capability": ProbeCapability.FLASH_IMAGE.value,
            "backend": config.probe.backend,
        }
    if blocked := ensure_file_allowed(config, path):
        return blocked

    try:
        image_path = Path(path).expanduser().resolve(strict=True)
        if not image_path.is_file():
            raise ValueError(f"Firmware path is not a file: {image_path}")
        if blocked := ensure_file_allowed(config, image_path):
            return blocked
        image_format = detect_firmware_format(image_path)
        if image_format == "elf":
            # ELF file size is dominated by debug info (DWARF); guard the
            # actual flash payload — loadable segment bytes — instead.
            image = load_firmware_image(image_path)
            if blocked := ensure_flash_program_allowed(config, image.total_size):
                return blocked
        elif blocked := ensure_file_size_allowed(config, image_path):
            return blocked
        if image_path.stat().st_size == 0:
            raise ValueError("Firmware image must not be empty.")
        if callable(flash_file := getattr(session.services.probe, "flash_file", None)):
            if image_format == "bin" and address is None:
                raise ValueError(BIN_ADDRESS_REQUIRED_MESSAGE)
            result = flash_file(
                str(image_path),
                address=address,
                erase_mode=erase_mode,
                verify=verify,
                reset_after=reset_after,
            )
        else:
            if image_format != "bin":
                raise ValueError(
                    f"The configured probe backend does not support "
                    f"{image_format.upper()} file flashing; provide a raw .bin "
                    "and its base address instead."
                )
            if address is None:
                raise ValueError(BIN_ADDRESS_REQUIRED_MESSAGE)
            payload = image_path.read_bytes()
            result = session.services.probe.flash_image(
                address=address,
                data=payload,
                erase_mode=erase_mode,
                verify=verify,
                reset_after=reset_after,
            )
        return {
            **result,
            "path": str(image_path),
            "size": image_path.stat().st_size,
            "cross_check": _flash_cross_check(session, image_path),
        }
    except Exception as e:
        return {
            "status": "error",
            "summary": str(e),
        }


def verify_flash(
    session: SessionState,
    address: int,
    data: list[int] | bytes,
) -> dict:
    try:
        payload = bytes(data) if not isinstance(data, bytes) else data
        if blocked := ensure_flash_payload_size_allowed(runtime_config_for(session), len(payload)):
            return blocked
        return session.services.probe.verify_flash(address=address, data=payload)
    except Exception as e:
        return {
            "status": "error",
            "summary": str(e),
        }
