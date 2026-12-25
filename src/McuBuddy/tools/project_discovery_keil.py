"""Keil MDK (UV4) project discovery and configuration backend."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from ..session import SessionState
from .project_discovery_base import (
    BaseProjectDiscovery,
    dedupe,
    first_or_none,
    pick_firmware_path,
    read_text,
    resolve_project_path as _resolve_project_path,
)

_TARGET_RE = re.compile(r"<TargetName>\s*([^<]+?)\s*</TargetName>", re.IGNORECASE)
_DEVICE_RE = re.compile(r"<Device>\s*([^<]+?)\s*</Device>", re.IGNORECASE)
_OUTPUT_RE = re.compile(r"<OutputName>\s*([^<]+?)\s*</OutputName>", re.IGNORECASE)
_OUTPUT_DIR_RE = re.compile(r"<OutputDirectory>\s*([^<]+?)\s*</OutputDirectory>", re.IGNORECASE)
_XML_FIELDS = {
    "TargetName": "targets",
    "Device": "devices",
    "OutputName": "output_names",
    "OutputDirectory": "output_dirs",
}


class KeilProjectDiscovery(BaseProjectDiscovery):
    backend = "keil_uv4"
    label = "Keil"

    def project_file_patterns(self) -> tuple[str, ...]:
        return ("*.uvprojx", "*.uvproj")

    def describe(self, project_path: Path) -> dict[str, Any]:
        project_path = project_path.expanduser()
        project_dir = project_path.parent
        uvoptx_path = project_path.with_suffix(".uvoptx")
        metadata = _extract_keil_metadata([project_path, uvoptx_path])
        firmware_outputs = _find_firmware_outputs(project_dir, metadata["output_dirs"])

        return {
            "project_path": str(project_path),
            "project_dir": str(project_dir),
            "uvoptx_path": str(uvoptx_path) if uvoptx_path.exists() else None,
            "targets": metadata["targets"],
            "devices": metadata["devices"],
            "output_names": metadata["output_names"],
            "output_dirs": metadata["output_dirs"],
            "firmware_outputs": firmware_outputs,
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
        try:
            selected, resolved_path, discovery = self._resolve_selection(root, project_path)
        except ValueError as exc:
            return {"status": "error", "summary": str(exc)}

        selected_target = target_name or first_or_none(selected["targets"])
        selected_elf = elf_path or pick_firmware_path(selected["firmware_outputs"])

        return self._apply_configuration(
            session,
            selected,
            resolved_path,
            selected_target=selected_target,
            selected_elf=selected_elf,
            build_path=build_path,
            build_log_path=build_log_path,
            flash_log_path=flash_log_path,
            discovery=discovery,
        )


def _extract_keil_metadata(paths: list[Path]) -> dict[str, list[str]]:
    metadata = {field: [] for field in _XML_FIELDS.values()}
    for path in paths:
        if not path.exists():
            continue
        parsed = _read_xml_values(path)
        if parsed is None:
            parsed = _read_text_values(path)
        for key, values in parsed.items():
            metadata[key].extend(values)
    return {key: dedupe(values) for key, values in metadata.items()}


def _read_xml_values(path: Path) -> dict[str, list[str]] | None:
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return None

    values = {field: [] for field in _XML_FIELDS.values()}
    for element in root.iter():
        field = _XML_FIELDS.get(_local_name(element.tag))
        if field and element.text:
            values[field].append(element.text)
    return values


def _read_text_values(path: Path) -> dict[str, list[str]]:
    text = read_text(path)
    return {
        "targets": _TARGET_RE.findall(text),
        "devices": _DEVICE_RE.findall(text),
        "output_names": _OUTPUT_RE.findall(text),
        "output_dirs": _OUTPUT_DIR_RE.findall(text),
    }


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_firmware_outputs(project_dir: Path, output_dirs: list[str]) -> list[dict[str, Any]]:
    search_roots = [
        *[_resolve_project_path(project_dir, output_dir) for output_dir in output_dirs],
        project_dir / "Objects",
        project_dir / "OBJ",
        project_dir / "Output",
        project_dir,
    ]
    seen: set[Path] = set()
    outputs = []
    for search_root in search_roots:
        if not search_root.exists():
            continue
        for path in sorted(search_root.glob("*")):
            if path.suffix.lower() not in {".axf", ".elf", ".hex", ".bin"}:
                continue
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            stat = path.stat()
            outputs.append(
                {
                    "path": str(path),
                    "kind": path.suffix.lower().lstrip("."),
                    "size_bytes": stat.st_size,
                    "last_modified": stat.st_mtime,
                }
            )
    outputs.sort(key=lambda item: (item["kind"] not in {"axf", "elf"}, -item["last_modified"]))
    return outputs
