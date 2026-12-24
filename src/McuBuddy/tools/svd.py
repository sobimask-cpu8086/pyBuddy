"""MCP tool functions for SVD peripheral register access."""

from __future__ import annotations

from ..session import SessionState
from ..svd_discovery import record_cached_svd, resolve_svd
from ..tool_safety import require_tool_confirmation


def svd_load(session: SessionState, svd_path: str | None = None) -> dict:
    """Load a CMSIS-SVD file; without a path, auto-locate one for the target chip."""
    next_tools = ["svd_list_peripherals", "svd_get_registers", "svd_read_peripheral"]
    target = session.config.probe.target or ""
    if svd_path:
        load_result = session.services.svd.load(svd_path)
        if load_result.get("status") == "ok":
            load_result["next_tools"] = next_tools
            record_cached_svd(target, svd_path, source="manual")
        return load_result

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
        load_result["source"] = result["source"]
        load_result["next_tools"] = next_tools
        record_cached_svd(target, result["path"], source=result["source"])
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
