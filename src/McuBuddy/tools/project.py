"""Project discovery and configuration facade.

Routes through a per-IDE backend (factory pattern, mirroring the build
runtime structure): Keil MDK and IAR EWARM discovery/configuration live in
``project_discovery_keil.py`` / ``project_discovery_iar.py`` and share the
common flow in ``project_discovery_base.py``.
"""

from __future__ import annotations

from pathlib import Path

from ..session import SessionState
from .project_discovery_base import BaseProjectDiscovery
from .project_discovery_iar import IarProjectDiscovery
from .project_discovery_keil import KeilProjectDiscovery

_BACKEND_CLASSES: dict[str, type[BaseProjectDiscovery]] = {
    "keil_uv4": KeilProjectDiscovery,
    "iar": IarProjectDiscovery,
}


def create_project_backend(backend: str) -> BaseProjectDiscovery:
    """Factory: build the discovery backend for an IDE (keil_uv4 / iar)."""
    try:
        return _BACKEND_CLASSES[backend]()
    except KeyError:
        raise ValueError(f"Unsupported project backend '{backend}'. Use keil_uv4 or iar.")


def _build_elf_snapshot(session: SessionState) -> dict[str, str | None]:
    return {
        "backend": session.config.build.backend,
        "project_path": session.config.build.project_path,
        "build_path": session.config.build.build_path,
        "target_name": session.config.build.target_name,
        "elf_path": session.config.elf.path,
    }


def _attach_overwrite_note(
    result: dict, previous: dict[str, str | None], session: SessionState
) -> dict:
    """Flag an advisory note when an existing session configuration is replaced.

    Only sessions that already had a project configured count: the first
    configuration is setup, not an overwrite. Reconfiguring stays a legal
    session-changing operation, so this never blocks the call.
    """
    if result.get("status") not in {"ok", "partial"} or not previous.get("project_path"):
        return result
    current = _build_elf_snapshot(session)
    changed = {
        field: {"from": value, "to": current.get(field)}
        for field, value in previous.items()
        if value != current.get(field)
    }
    if not changed:
        return result
    note = "; ".join(f"{field}: {c['from']} -> {c['to']}" for field, c in changed.items())
    return {
        **result,
        "summary": f"{result.get('summary', '')} Previous configuration overwritten ({note}).",
        "previous_config_overwritten": changed,
    }


def discover_projects(root: str, max_depth: int = 6, backend: str | None = None) -> dict:
    """Discover Keil MDK and IAR EWARM projects under a directory.

    Each entry carries a ``backend`` field (``keil_uv4`` or ``iar``).
    ``backend`` filters the result to one IDE kind.
    """
    if backend not in (None, "keil_uv4", "iar"):
        return {
            "status": "error",
            "summary": f"Unsupported backend filter '{backend}'. Use keil_uv4 or iar.",
        }
    root_path = Path(root).expanduser().resolve()
    if not root_path.exists():
        return {
            "status": "error",
            "summary": f"Discovery root does not exist: {root}",
            "root": str(root_path),
        }

    keil_projects = _BACKEND_CLASSES["keil_uv4"]().discover(root_path, max_depth)
    iar_projects = _BACKEND_CLASSES["iar"]().discover(root_path, max_depth)
    for entry in keil_projects:
        entry["backend"] = "keil_uv4"
    for entry in iar_projects:
        entry["backend"] = "iar"

    if backend == "keil_uv4":
        projects = keil_projects
    elif backend == "iar":
        projects = iar_projects
    else:
        projects = keil_projects + iar_projects

    return {
        "status": "ok",
        "summary": f"Found {len(keil_projects)} Keil and {len(iar_projects)} IAR project(s).",
        "root": str(root_path),
        "keil_count": len(keil_projects),
        "iar_count": len(iar_projects),
        "projects": projects,
    }


def configure_project(
    session: SessionState,
    root: str | None = None,
    project_path: str | None = None,
    backend: str | None = None,
    build_path: str | None = None,
    target_name: str | None = None,
    elf_path: str | None = None,
    build_log_path: str | None = None,
    flash_log_path: str | None = None,
) -> dict:
    """Configure build and ELF paths for a Keil or IAR project.

    ``backend`` selects the IDE (``keil_uv4`` or ``iar``); when omitted it is
    inferred from the project file suffix. Without ``project_path``, the
    project is discovered under ``root`` (optionally filtered by backend)
    and the first match is configured.
    """
    if backend not in (None, "keil_uv4", "iar"):
        return {
            "status": "error",
            "summary": f"Unsupported backend '{backend}'. Use keil_uv4 or iar.",
        }

    if project_path is None:
        if root is None:
            return {
                "status": "error",
                "summary": "Pass project_path or root for project discovery.",
            }
        discovery = discover_projects(root, backend=backend)
        if discovery["status"] != "ok":
            return discovery
        projects = discovery["projects"]
        if not projects:
            wanted = backend or "Keil/IAR"
            return {
                "status": "error",
                "summary": f"No {wanted} project found under {root}.",
                "discovery": discovery,
            }
        selected = projects[0]
        resolved_backend = selected["backend"]
        selected_project_path = selected["project_path"]
    else:
        resolved = Path(project_path).expanduser().resolve()
        suffix = resolved.suffix.lower()
        inferred = "iar" if suffix in {".ewp", ".eww"} else "keil_uv4"
        resolved_backend = backend or inferred
        if backend is not None and backend != inferred:
            return {
                "status": "error",
                "summary": (
                    f"Backend '{backend}' does not match project file "
                    f"{resolved.name} (inferred '{inferred}')."
                ),
            }
        selected_project_path = str(resolved)

    previous = _build_elf_snapshot(session)
    result = create_project_backend(resolved_backend).configure(
        session,
        project_path=selected_project_path,
        build_path=build_path,
        target_name=target_name,
        elf_path=elf_path,
        build_log_path=build_log_path,
        flash_log_path=flash_log_path,
    )
    return _attach_overwrite_note(result, previous, session)


def discover_keil_projects(root: str, max_depth: int = 6) -> dict:
    """Discover Keil MDK projects and likely firmware outputs under a directory."""
    return create_project_backend("keil_uv4").discover_envelope(root, max_depth)


def configure_keil_project(
    session: SessionState,
    root: str | None = None,
    project_path: str | None = None,
    build_path: str | None = None,
    target_name: str | None = None,
    elf_path: str | None = None,
    build_log_path: str | None = None,
    flash_log_path: str | None = None,
) -> dict:
    """Configure Keil build and ELF paths using explicit values or auto-discovery."""
    previous = _build_elf_snapshot(session)
    result = create_project_backend("keil_uv4").configure(
        session,
        root=root,
        project_path=project_path,
        build_path=build_path,
        target_name=target_name,
        elf_path=elf_path,
        build_log_path=build_log_path,
        flash_log_path=flash_log_path,
    )
    return _attach_overwrite_note(result, previous, session)
