"""IAR EWARM (.ewp) project discovery and configuration backend."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from ..firmware_outputs import iar_firmware_output
from ..session import SessionState
from .project_discovery_base import BaseProjectDiscovery

_IAR_DEVICE_OPTION = "OGChipSelectEditMenu"


class IarProjectDiscovery(BaseProjectDiscovery):
    backend = "iar"
    label = "IAR"

    def project_file_patterns(self) -> tuple[str, ...]:
        return ("*.ewp",)

    def describe(self, ewp_path: Path) -> dict[str, Any]:
        ewp = ewp_path.expanduser().resolve()
        project_dir = ewp.parent
        try:
            root = ET.parse(ewp).getroot()
        except (ET.ParseError, OSError):
            return {
                "project_path": str(ewp),
                "project_dir": str(project_dir),
                "targets": [],
                "devices": [],
                "output_names": [],
                "output_dirs": [],
                "firmware_outputs": [],
                "parse_error": f"Unreadable IAR project file: {ewp}",
            }

        targets = []
        for config in root.iter("configuration"):
            name = (config.findtext("name") or "").strip()
            if name and name not in targets:
                targets.append(name)

        device = None
        for option in root.iter("option"):
            if (option.findtext("name") or "").strip() == _IAR_DEVICE_OPTION:
                state = option.findtext("state") or ""
                first = state.split("\t")[0].strip()
                device = first or None
                break

        output_dirs: list[str] = []
        firmware_outputs: list[dict[str, Any]] = []
        for target in targets:
            derived = iar_firmware_output(ewp, target)
            if derived is None:
                continue
            if str(derived.parent) not in output_dirs:
                output_dirs.append(str(derived.parent))
            firmware_outputs.append(
                {
                    "path": str(derived),
                    "kind": "elf",
                    "exists": derived.is_file(),
                    "configuration": target,
                }
            )

        eww_path = ewp.with_suffix(".eww")
        return {
            "project_path": str(ewp),
            "project_dir": str(project_dir),
            "eww_path": str(eww_path) if eww_path.exists() else None,
            "targets": targets,
            "devices": [device] if device else [],
            "output_names": [out["path"] for out in firmware_outputs],
            "output_dirs": output_dirs,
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

        selected_target = target_name or (
            selected["targets"][0] if selected["targets"] else None
        )
        selected_elf = elf_path
        if selected_elf is None:
            # Prefer the output of the selected configuration; fall back to
            # the first existing one only when that configuration has not
            # been built yet.
            for output in selected["firmware_outputs"]:
                if (
                    selected_target is not None
                    and output["configuration"] == selected_target
                    and output["exists"]
                ):
                    selected_elf = output["path"]
                    break
            if selected_elf is None:
                for output in selected["firmware_outputs"]:
                    if output["exists"]:
                        selected_elf = output["path"]
                        break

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
