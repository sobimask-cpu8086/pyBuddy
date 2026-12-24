from __future__ import annotations

from pathlib import Path

from ..session import SessionState
from ..security_guards import (
    ensure_file_allowed,
    ensure_file_size_allowed,
    runtime_config_for,
)
from ..tool_safety import require_tool_confirmation
from .configuration import build_config_status


def _build_setup_block(session: SessionState) -> dict | None:
    """Return a needs_input block when the build backend is not fully configured."""
    setup = build_config_status(session)
    if setup.get("status") == "ok":
        return None
    return {
        "status": "needs_input",
        "summary": "Build toolchain is not configured; ask the user, then call configure_build.",
        "build_setup": setup,
    }


def build_project(
    session: SessionState,
    timeout_seconds: int = 600,
    build_mode: str = "incremental",
) -> dict:
    """Build the firmware. Default 600s.

    build_mode: 'incremental' (default) compiles only changed sources; 'full'
    forces a clean rebuild — use it after toolchain/config changes, when
    artifacts are suspected stale, before releases, or when the user asks for
    a full rebuild (IAR full rebuild of several hundred files takes minutes;
    incremental typically finishes in seconds). Large builds may still need a
    larger timeout_seconds (e.g. 900 for full rebuilds).
    """
    if block := _build_setup_block(session):
        return block
    return session.services.build.build(
        build=session.config.build,
        elf=session.config.elf,
        timeout_seconds=timeout_seconds,
        build_mode=build_mode,
    )


def flash_firmware(
    session: SessionState,
    timeout_seconds: int = 120,
    confirm: bool = False,
) -> dict:
    if blocked := require_tool_confirmation("flash_firmware", confirm):
        return blocked
    if block := _build_setup_block(session):
        return block
    config = runtime_config_for(session)
    if session.config.elf.path:
        if blocked := ensure_file_allowed(config, session.config.elf.path):
            return blocked
        if Path(session.config.elf.path).exists() and (
            blocked := ensure_file_size_allowed(config, session.config.elf.path)
        ):
            return blocked

    disconnect_note = None
    try:
        disconnect_note = session.services.probe.disconnect()
    except Exception:
        disconnect_note = None

    result = session.services.build.flash(
        build=session.config.build,
        elf=session.config.elf,
        timeout_seconds=timeout_seconds,
    )
    if disconnect_note:
        result["probe_disconnect"] = disconnect_note
    return result
