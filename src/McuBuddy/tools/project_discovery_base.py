"""Shared plumbing for project discovery backends (Keil, IAR, ...).

Mirrors the build-runtime structure (``build_runtime_base.py``): a small
base class holds the common discovery/configure flow, concrete backends
implement parsing and IDE-specific configuration, and ``tools/project.py``
is the facade that routes through the factory.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..session import SessionState
from .configuration import configure_build, configure_elf


class BaseProjectDiscovery:
    """Common flow shared by all IDE project backends."""

    backend: str = ""
    label: str = ""

    def describe(self, project_path: Path) -> dict[str, Any]:
        raise NotImplementedError

    def project_file_patterns(self) -> tuple[str, ...]:
        raise NotImplementedError

    def discover(self, root: Path, max_depth: int) -> list[dict[str, Any]]:
        return [self.describe(path) for path in iter_project_files(
            root, self.project_file_patterns(), max_depth
        )]

    def discover_envelope(self, root: str | Path, max_depth: int = 6) -> dict[str, Any]:
        """Single-IDE discovery envelope (legacy tool result shape)."""
        root_path = Path(root).expanduser().resolve()
        if not root_path.exists():
            return {
                "status": "error",
                "summary": f"Discovery root does not exist: {root}",
                "root": str(root_path),
            }
        projects = self.discover(root_path, max_depth)
        return {
            "status": "ok",
            "summary": f"Found {len(projects)} {self.label} project(s).",
            "root": str(root_path),
            "projects": projects,
        }

    def configure(
        self,
        session: SessionState,
        *,
        root: str | None = None,
        project_path: str | None = None,
        build_path: str | None = None,
        target_name: str | None = None,
        elf_path: str | None = None,
        build_log_path: str | None = None,
        flash_log_path: str | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def _resolve_selection(
        self,
        root: str | None,
        project_path: str | None,
    ) -> tuple[dict[str, Any], str, dict[str, Any] | None]:
        """Select a project from an explicit path or a same-backend discovery."""
        if project_path is not None:
            resolved = Path(project_path).expanduser().resolve()
            return self.describe(resolved), str(resolved), None
        if root is None:
            raise ValueError("Pass project_path or root for project discovery.")
        root_path = Path(root).expanduser().resolve()
        if not root_path.exists():
            raise ValueError(f"Discovery root does not exist: {root}")
        projects = self.discover(root_path, max_depth=6)
        if not projects:
            raise ValueError(f"No {self.label} project found under {root}.")
        selected = projects[0]
        return selected, selected["project_path"], {
            "status": "ok",
            "summary": f"Found {len(projects)} {self.label} project(s).",
            "root": str(root_path),
            "projects": projects,
        }

    def _finish_configuration(
        self,
        session: SessionState,
        selected: dict[str, Any],
        project_path: str,
        *,
        selected_target: str | None,
        selected_elf: str | None,
        build_result: dict[str, Any],
        elf_result: dict[str, Any] | None,
        discovery: dict[str, Any] | None,
        build_path: str | None,
    ) -> dict[str, Any]:
        missing = []
        if build_path is None and not session.config.build.build_path:
            missing.append("build_path")
        if selected_target is None:
            missing.append("target_name")
        if selected_elf is None:
            missing.append("elf_path")

        status = "partial" if missing else "ok"
        summary = f"Configured {self.label} project."
        if missing:
            summary += " Missing " + ", ".join(missing) + "."

        return {
            "status": status,
            "summary": summary,
            "selected_project": selected,
            "selected_target": selected_target,
            "selected_elf": selected_elf,
            "build": build_result,
            "elf": elf_result,
            "missing": missing,
            "discovery": discovery,
            "config": session.config.model_dump(),
        }

    def _apply_configuration(
        self,
        session: SessionState,
        selected: dict[str, Any],
        project_path: str,
        *,
        selected_target: str | None,
        selected_elf: str | None,
        build_path: str | None,
        build_log_path: str | None,
        flash_log_path: str | None,
        discovery: dict[str, Any] | None,
    ) -> dict[str, Any]:
        build_result = configure_build(
            session,
            backend=self.backend,
            build_path=build_path,
            project_path=project_path,
            target_name=selected_target,
            build_log_path=build_log_path,
            flash_log_path=flash_log_path,
        )
        elf_result = configure_elf(session, selected_elf) if selected_elf else None
        return self._finish_configuration(
            session,
            selected,
            project_path,
            selected_target=selected_target,
            selected_elf=selected_elf,
            build_result=build_result,
            elf_result=elf_result,
            discovery=discovery,
            build_path=build_path,
        )


def iter_project_files(
    root: Path, patterns: tuple[str, ...], max_depth: int
) -> list[Path]:
    results: list[Path] = []
    for pattern in patterns:
        for path in root.rglob(pattern):
            try:
                depth = len(path.relative_to(root).parts) - 1
            except ValueError:
                continue
            if depth <= max_depth:
                results.append(path)
    return sorted(set(results))


def resolve_project_path(project_dir: Path, value: str) -> Path:
    path = Path(value.strip().replace("\\", "/"))
    if path.is_absolute():
        return path
    return project_dir / path


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def dedupe(values: list[str]) -> list[str]:
    result = []
    seen = set()
    for value in values:
        clean = value.strip()
        if clean and clean not in seen:
            seen.add(clean)
            result.append(clean)
    return result


def first_or_none(values: list[str]) -> str | None:
    return values[0] if values else None


def pick_firmware_path(outputs: list[dict[str, Any]]) -> str | None:
    for output in outputs:
        if output["kind"] in {"axf", "elf"}:
            return output["path"]
    return None
