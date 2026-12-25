"""MCP tool functions for SVD peripheral register access."""

from __future__ import annotations

from pathlib import Path

from ..session import SessionState
from ..session_config_store import save_snapshot
from ..svd_discovery import resolve_svd
from ..tool_safety import require_tool_confirmation

_NEXT_TOOLS = ["svd_list_peripherals", "svd_get_registers", "svd_read_peripheral"]


def _persist_session_config(session: SessionState) -> None:
    """Best-effort persistence; see tools/configuration.py for the env seam."""
    import os

    override = os.environ.get("MCUBUDDY_SESSION_CONFIG_STORE")
    save_snapshot(session, store_path=Path(override) if override else None)


def svd_load(session: SessionState, svd_path: str | None = None) -> dict:
    """Load a CMSIS-SVD file; without a path, use session config or auto-locate."""
    source = None
    if svd_path is None:
        configured = session.config.svd.path
        if configured and Path(configured).is_file():
            svd_path = configured
            source = "session_config"

    if svd_path:
        load_result = session.services.svd.load(svd_path)
        if load_result.get("status") == "ok":
            session.config.svd.path = svd_path
            _persist_session_config(session)
            load_result["next_tools"] = _NEXT_TOOLS
            if source:
                load_result["source"] = source
        return load_result

    target = session.config.probe.target or ""
    result = resolve_svd(
        target,
        project_path=session.config.build.project_path,
    )
    if result["status"] != "ok":
        return {
            "status": "error",
            "summary": (
                f"No SVD file found locally for target '{target}'. "
                "Obtain one (vendor SDK / CMSIS pack / cmsis-svd-data) and call "
                "svd_load with an explicit path."
            ),
            **result,
        }
    load_result = session.services.svd.load(result["path"])
    if load_result.get("status") == "ok":
        session.config.svd.path = result["path"]
        _persist_session_config(session)
        load_result["source"] = result["source"]
        load_result["next_tools"] = _NEXT_TOOLS
    return load_result


def svd_list_peripherals(session: SessionState) -> dict:
    """List all peripherals defined in the loaded SVD."""
    return session.services.svd.list_peripherals()


def svd_get_registers(session: SessionState, peripheral: str) -> dict:
    """Return the register layout for a peripheral (no hardware read)."""
    return session.services.svd.get_peripheral_registers(peripheral)


def svd_read_peripheral(
    session: SessionState,
    peripheral: str,
    include_fields: bool = True,
) -> dict:
    """Read all register values for a peripheral and interpret each field.

    Requires probe to be connected and target to be halted.
    """
    if not session.services.svd.is_loaded:
        return {
            "status": "error",
            "summary": "No SVD file loaded. Call svd_load first.",
        }
    return session.services.svd.read_peripheral_state(
        peripheral, session.services.probe, include_fields=include_fields
    )


def svd_write_register(
    session: SessionState,
    peripheral: str,
    register: str,
    value: int,
    confirm: bool = False,
) -> dict:
    if blocked := require_tool_confirmation("svd_write_register", confirm):
        return blocked
    if not session.services.svd.is_loaded:
        return {"status": "error", "summary": "No SVD file loaded. Call svd_load first."}
    return session.services.svd.write_register(peripheral, register, value, session.services.probe)


def svd_write_field(
    session: SessionState,
    peripheral: str,
    register: str,
    field: str,
    value: int,
    confirm: bool = False,
) -> dict:
    if blocked := require_tool_confirmation("svd_write_field", confirm):
        return blocked
    if not session.services.svd.is_loaded:
        return {"status": "error", "summary": "No SVD file loaded. Call svd_load first."}
    return session.services.svd.write_field(peripheral, register, field, value, session.services.probe)
