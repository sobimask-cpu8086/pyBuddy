from __future__ import annotations

from pathlib import Path

from ..backends.probe.base import ProbeCapability, probe_supports
from ..chip_matcher import match_chip_name as _match_chip_name
from ..chip_matcher import normalize_backend_name as _normalize_backend_name
from ..config import ConnectAttempt, connect_attempts_to_dicts, get_builtin_profiles
from ..device_patch_manager import list_supported_targets as _list_supported_targets
from ..device_patch_manager import resolve_device_patch as _resolve_device_patch
from ..session import SessionState, create_build_backend, create_probe_backend
from ..security_guards import ensure_file_allowed, runtime_config_for
from ..tool_safety import DEFAULT_TOOL_NAMES


def describe_tool_surface(session: SessionState) -> dict:
    selected = sorted(session.config.server.toolsets)
    probe_enabled = "probe" in selected
    return {
        "profile": session.config.server.tool_profile,
        "default_tool_count": len(DEFAULT_TOOL_NAMES),
        "selected_toolsets": selected,
        "probe_debug_tools_enabled": probe_enabled,
        "restart_required": not probe_enabled,
        "debug_tool_hint": (
            "Probe debugging tools are enabled for this server process."
            if probe_enabled
            else "Set MCUBUDDY_TOOLSETS=probe before starting McuBuddy, then restart the MCP client to enable breakpoints, run control, stepping, symbols, and locals."
        ),
    }


def get_runtime_config(session: SessionState) -> dict:
    return {
        "status": "ok",
        "summary": "Loaded current McuBuddy runtime configuration.",
        "config": session.config.model_dump(),
        "tool_surface": describe_tool_surface(session),
    }


def list_demo_profiles() -> dict:
    profiles = get_builtin_profiles()
    return {
        "status": "ok",
        "summary": f"Found {len(profiles)} built-in demo profile(s).",
        "profiles": {name: profile.model_dump() for name, profile in profiles.items()},
    }


def load_demo_profile(session: SessionState, profile_name: str) -> dict:
    profiles = get_builtin_profiles()
    if profile_name not in profiles:
        return {
            "status": "error",
            "summary": f"Unknown demo profile: {profile_name}.",
            "available_profiles": sorted(profiles.keys()),
        }

    profile = profiles[profile_name]
    session.config.apply_profile(profile)
    return {
        "status": "ok",
        "summary": f"Loaded demo profile {profile_name}.",
        "config": session.config.model_dump(),
    }


def configure_probe(
    session: SessionState,
    target: str | None = None,
    unique_id: str | None = None,
    backend: str | None = None,
    jlink_dll_path: str | None = None,
    probe_rs_sidecar_path: str | None = None,
    probe_rs_wire_protocol: str | None = None,
    probe_rs_speed_khz: int | None = None,
    probe_rs_core_index: int | None = None,
    probe_rs_halt_on_connect: bool | None = None,
    pack_path: str | None = None,
    pack_paths: list[str] | None = None,
    connect_attempts: list[dict[str, object]] | None = None,
) -> dict:
    """Set probe connection parameters (target chip name and optional probe serial)."""
    requested_backend = backend or session.config.probe.backend
    next_backend = _normalize_backend_name(requested_backend)
    if next_backend is None:
        return {
            "status": "error",
            "summary": f"Unknown probe backend: {requested_backend}",
            "supported_backends": ["jlink", "probe-rs", "pyocd"],
        }

    next_config = session.config.probe.model_copy(deep=True)
    next_config.backend = next_backend
    if probe_rs_wire_protocol not in {None, "jtag", "swd"}:
        return {
            "status": "error",
            "summary": "probe_rs_wire_protocol must be 'jtag' or 'swd'.",
        }
    if probe_rs_speed_khz is not None and probe_rs_speed_khz < 1:
        return {
            "status": "error",
            "summary": "probe_rs_speed_khz must be at least 1.",
        }
    if probe_rs_core_index is not None and probe_rs_core_index < 0:
        return {
            "status": "error",
            "summary": "probe_rs_core_index must not be negative.",
        }
    if unique_id is not None:
        next_config.unique_id = unique_id
    if jlink_dll_path is not None:
        next_config.jlink_dll_path = jlink_dll_path
    if probe_rs_sidecar_path is not None:
        next_config.probe_rs_sidecar_path = probe_rs_sidecar_path
    if probe_rs_wire_protocol is not None:
        next_config.probe_rs_wire_protocol = probe_rs_wire_protocol
    if probe_rs_speed_khz is not None:
        next_config.probe_rs_speed_khz = probe_rs_speed_khz
    if probe_rs_core_index is not None:
        next_config.probe_rs_core_index = probe_rs_core_index
    if probe_rs_halt_on_connect is not None:
        next_config.probe_rs_halt_on_connect = probe_rs_halt_on_connect
    if pack_paths is not None:
        next_config.pack_paths = list(pack_paths)
    if pack_path is not None and pack_path not in next_config.pack_paths:
        next_config.pack_paths.append(pack_path)
    if connect_attempts is not None:
        try:
            next_config.connect_attempts = [
                ConnectAttempt.model_validate(attempt) for attempt in connect_attempts
            ]
        except ValueError as exc:
            return {
                "status": "error",
                "summary": f"Invalid probe connection attempt: {exc}",
            }

    matched_target = None
    match_result = None
    patch_result = None
    if target is not None:
        match_result = _match_chip_name(target, backend=next_backend)
        matched_target = match_result["matched_target"]
        next_config.target = matched_target
        patch_result = _resolve_device_patch(target, backend=next_backend)

    recreate_probe = False
    if backend is not None and next_backend != session.config.probe.backend:
        recreate_probe = True
    if next_backend == "jlink" and jlink_dll_path is not None:
        recreate_probe = True
    if next_backend == "probe-rs" and probe_rs_sidecar_path is not None:
        recreate_probe = True

    candidate_probe = session.services.probe
    if recreate_probe:
        try:
            candidate_probe = create_probe_backend(
                next_backend,
                jlink_dll_path=next_config.jlink_dll_path,
                probe_rs_sidecar_path=next_config.probe_rs_sidecar_path,
            )
        except ValueError as exc:
            return {
                "status": "error",
                "summary": str(exc),
            }

    try:
        if probe_supports(candidate_probe, ProbeCapability.PACK_PATHS):
            candidate_probe.set_pack_paths(next_config.pack_paths)
        connect_hints = patch_result["connect_hints"] if patch_result is not None else None
        if next_config.connect_attempts:
            connect_hints = {"attempts": connect_attempts_to_dicts(next_config.connect_attempts)}
        if connect_hints is not None and probe_supports(
            candidate_probe, ProbeCapability.CONNECT_HINTS
        ):
            candidate_probe.set_connect_hints(connect_hints)
    except Exception as exc:
        if recreate_probe:
            try:
                candidate_probe.disconnect()
            except Exception:
                pass
        return {
            "status": "error",
            "summary": f"Could not prepare the probe backend: {exc}",
        }

    if recreate_probe:
        try:
            disconnect_result = session.services.probe.disconnect()
            if disconnect_result.get("status") == "error":
                raise RuntimeError(disconnect_result.get("summary", "disconnect failed"))
        except Exception as exc:
            try:
                candidate_probe.disconnect()
            except Exception:
                pass
            return {
                "status": "error",
                "summary": f"Could not disconnect the current probe backend: {exc}",
            }
        session.services.probe = candidate_probe

    session.config.probe = next_config
    _persist_session_config(session)
    result = {
        "status": "ok",
        "summary": "Updated probe configuration.",
        "probe": session.config.probe.model_dump(),
    }
    if target is not None:
        assert match_result is not None
        assert patch_result is not None
        result["target_match"] = match_result
        result["target_patch"] = patch_result
        if matched_target != target:
            result["summary"] = (
                f"Updated probe configuration. Matched target '{target}' to '{matched_target}'."
            )
    return result


def match_chip_name(target: str, backend: str = "pyocd") -> dict:
    return _match_chip_name(target, backend=backend)


def get_target_info(target: str, backend: str = "pyocd") -> dict:
    return _resolve_device_patch(target, backend=backend)


def list_supported_targets(backend: str | None = None) -> dict:
    return _list_supported_targets(backend=backend)


def configure_log(
    session: SessionState,
    uart_port: str | None = None,
    uart_baudrate: int | None = None,
) -> dict:
    """Set UART log channel parameters."""
    if uart_port is not None:
        session.config.log.port = uart_port
    if uart_baudrate is not None:
        session.config.log.baudrate = uart_baudrate
    return {
        "status": "ok",
        "summary": "Updated log configuration.",
        "log": session.config.log.model_dump(),
    }


def configure_elf(
    session: SessionState,
    elf_path: str,
) -> dict:
    """Set the path to the ELF/AXF file for symbol resolution and load it now.

    Loads symbols, line entries, locals, and CFI eagerly so subsequent
    tools (read_stopped_context, backtrace, symbol read/write) resolve
    without an extra elf_load call.
    """
    base = _configured_project_directory(session)
    elf_path = str(_absolute_path(elf_path, base=base))
    if blocked := ensure_file_allowed(runtime_config_for(session), elf_path):
        return blocked
    session.config.elf.path = elf_path
    try:
        load_result = session.services.elf.load(elf_path)
    except Exception as exc:
        return {
            "status": "error",
            "summary": f"ELF path set to {elf_path}, but loading failed: {exc}",
            "elf": session.config.elf.model_dump(),
        }
    _persist_session_config(session)
    return {
        "status": "ok",
        "summary": (
            f"ELF loaded from {elf_path}: {load_result['symbol_count']} symbol(s), "
            f"{load_result['line_entry_count']} line entry(ies), "
            f"{load_result['func_with_locals']} function(s) with locals."
        ),
        "elf": session.config.elf.model_dump(),
        "symbol_count": load_result["symbol_count"],
        "line_entry_count": load_result["line_entry_count"],
        "func_with_locals": load_result["func_with_locals"],
        "cfi_entries": load_result["cfi_entries"],
    }


def _persist_session_config(session: SessionState) -> None:
    """Best-effort persistence; MCUBUDDY_SESSION_CONFIG_STORE redirects the
    store file (tests set it to a tmp path so real ~/.mcubuddy stays clean)."""
    import os

    from ..session_config_store import save_snapshot

    override = os.environ.get("MCUBUDDY_SESSION_CONFIG_STORE")
    save_snapshot(session, store_path=Path(override) if override else None)


SUPPORTED_BUILD_BACKENDS = ("keil_uv4", "iar")

_BUILD_BACKEND_RULES = {
    # backend -> (project 文件扩展名元组, build_path 字段说明)
    "keil_uv4": ((".uvprojx", ".uvproj"), "UV4.exe"),
    "iar": ((".eww", ".ewp"), "IarBuild.exe"),
}


def configure_build(
    session: SessionState,
    backend: str | None = None,
    build_path: str | None = None,
    project_path: str | None = None,
    target_name: str | None = None,
    build_log_path: str | None = None,
    flash_log_path: str | None = None,
) -> dict:
    """Set build/flash parameters for the selected build backend.

    backend: "keil_uv4" or "iar". None keeps the currently configured backend.
    build_path: toolchain executable path (Keil: UV4.exe / IAR: IarBuild.exe).
    project_path: IDE project file (.uvprojx/.uvproj or .eww/.ewp).
    target_name: build configuration name inside the project
    (Keil target / IAR configuration), e.g. "Debug" or "Release".
    """
    effective_backend = backend or session.config.build.backend
    if effective_backend not in SUPPORTED_BUILD_BACKENDS:
        return {
            "status": "error",
            "summary": f"Unknown build backend: {effective_backend}",
            "supported_backends": list(SUPPORTED_BUILD_BACKENDS),
        }

    if project_path is not None:
        resolved_project = str(_absolute_path(project_path))
        allowed_exts = _BUILD_BACKEND_RULES[effective_backend][0]
        if not resolved_project.lower().endswith(allowed_exts):
            return {
                "status": "error",
                "summary": (
                    f"backend '{effective_backend}' expects a project file ending in "
                    f"{', '.join(allowed_exts)}, got: {resolved_project}"
                ),
            }
        session.config.build.project_path = resolved_project
    project_dir = _configured_project_directory(session)

    if backend is not None:
        previous_backend = session.config.build.backend
        session.config.build.backend = backend
        if backend != previous_backend:
            session.services.build = create_build_backend(backend)
    if build_path is not None:
        session.config.build.build_path = str(_absolute_path(build_path))
    if target_name is not None:
        session.config.build.target_name = target_name
    if build_log_path is not None:
        session.config.build.build_log_path = str(_absolute_path(build_log_path, base=project_dir))
    if flash_log_path is not None:
        session.config.build.flash_log_path = str(_absolute_path(flash_log_path, base=project_dir))
    _persist_session_config(session)
    return {
        "status": "ok",
        "summary": f"Updated build configuration (backend: {session.config.build.backend}).",
        "build": session.config.build.model_dump(),
    }


def build_config_status(session: SessionState) -> dict:
    """Report whether the build backend is configured, or what the user must supply."""
    build = session.config.build
    if build.backend not in SUPPORTED_BUILD_BACKENDS:
        return {
            "status": "needs_input",
            "summary": "Build backend has not been configured.",
            "missing": ["backend", "build_path", "project_path", "target_name"],
            "options": list(SUPPORTED_BUILD_BACKENDS),
            "field_notes": {
                "backend": "Which IDE builds the firmware: keil_uv4 (Keil MDK) or iar (IAR EWARM).",
                "build_path": "Full path to the toolchain command-line builder: UV4.exe for Keil, IarBuild.exe for IAR.",
                "project_path": "Path to the IDE project file: .uvprojx/.uvproj for Keil, .eww/.ewp for IAR.",
                "target_name": "The build configuration name defined inside the IDE project (Keil target or IAR configuration), e.g. 'Debug' or 'Release'. Ask the user to open the project's target/configuration list and pick one.",
            },
            "hint": (
                "Preferred: call discover_projects(root=<project parent dir>) to "
                "find the project, then configure_project(...) to configure build "
                "and ELF in one step (backend is inferred from the file suffix). "
                "Fallback: ask the user which build toolchain the project uses "
                "(keil_uv4 or iar), then call configure_build with backend, "
                "build_path, project_path and target_name. Explain field meanings "
                "from field_notes when asking — do not assume the user knows IDE jargon."
            ),
        }
    expected_exts, tool_exe_hint = _BUILD_BACKEND_RULES[build.backend]
    missing: list[str] = []
    if not build.build_path:
        missing.append("build_path")
    if not build.project_path:
        missing.append("project_path")
    elif not build.project_path.lower().endswith(expected_exts):
        missing.append(f"project_path must end with {', '.join(expected_exts)} for backend '{build.backend}'")
    if not build.target_name:
        missing.append("target_name")
    if missing:
        return {
            "status": "needs_input",
            "summary": f"Build backend '{build.backend}' is selected but configuration is incomplete.",
            "missing": missing,
            "field_notes": {
                "build_path": f"Full path to the toolchain command-line builder: {tool_exe_hint}.",
                "project_path": f"Path to the IDE project file ({', '.join(expected_exts)}).",
                "target_name": "The build configuration name defined inside the IDE project (Keil target or IAR configuration), e.g. 'Debug' or 'Release'.",
            },
            "hint": f"build_path should point to {tool_exe_hint}. Ask the user, then call configure_build.",
        }
    return {
        "status": "ok",
        "backend": build.backend,
        "build_path": build.build_path,
        "project_path": build.project_path,
        "target_name": build.target_name,
    }


def _configured_project_directory(session: SessionState) -> Path | None:
    project_path = session.config.build.project_path
    return Path(project_path).parent if project_path else None


def _absolute_path(path: str, *, base: Path | None = None) -> Path:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute() and base is not None:
        candidate = base / candidate
    return candidate.resolve()


def connect_with_config(session: SessionState) -> dict:
    target = session.config.probe.target
    uart_port = session.config.log.port
    elf_path = session.config.elf.path

    results: dict[str, dict] = {}
    missing = []
    errors: dict[str, str] = {}

    if not target:
        missing.append("probe.target")
    else:
        try:
            from .probe import connect_probe

            results["probe"] = connect_probe(
                session,
                target=target,
                unique_id=session.config.probe.unique_id,
            )
        except Exception as exc:
            errors["probe"] = str(exc)

    if not uart_port:
        missing.append("log.port")
    else:
        try:
            results["log"] = session.services.log.connect(
                port=uart_port,
                baudrate=session.config.log.baudrate,
            )
        except Exception as exc:
            errors["log"] = str(exc)

    if not elf_path:
        missing.append("elf.path")
    else:
        try:
            results["elf"] = session.services.elf.load(elf_path)
        except Exception as exc:
            errors["elf"] = str(exc)

    if missing or errors:
        status = "partial"
        details = []
        if missing:
            details.append(f"missing {', '.join(missing)}")
        if errors:
            details.append(
                "errors: " + ", ".join(f"{name}={message}" for name, message in errors.items())
            )
        summary = "Connected available configured resources; " + "; ".join(details) + "."
    else:
        status = "ok"
        summary = "Connected configured resources."
    return {
        "status": status,
        "summary": summary,
        "results": results,
        "missing": missing,
        "errors": errors,
        "config": session.config.model_dump(),
    }
