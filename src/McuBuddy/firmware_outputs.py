"""Derive firmware output paths from toolchain project files.

Instead of guessing or scanning directories, the firmware image location is
read from the build project itself:

- IAR ``.ewp``: ``configuration[name=<target>]/General/ExePath`` (output dir)
  plus ``ILINK/IlinkOutputFile`` (output file name), with IAR path variables
  (``$PROJ_DIR$``, ``$PROJ_FNAME$``) expanded. Default output name is
  ``<project>.out``.
- Keil ``.uvprojx``: ``TargetOption/Output/OutputDirectory`` +
  ``OutputName``; the executable image is ``<OutputName>.axf``.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


def _expand_iar_vars(value: str, project_dir: Path, project_stem: str) -> str:
    return (
        value.replace("$PROJ_DIR$", str(project_dir))
        .replace("$PROJ_FNAME$", project_stem)
        .replace("$PROJ_NAME$", project_stem)
    )


def _first_option_state(settings: ET.Element, option_name: str) -> str | None:
    for option in settings.iter("option"):
        if (option.findtext("name") or "").strip() == option_name:
            state = option.findtext("state")
            if state:
                return state
    return None


def _pick_configuration(root: ET.Element, target_name: str | None) -> ET.Element | None:
    if target_name:
        for config in root.iter("configuration"):
            if (config.findtext("name") or "").strip() == target_name:
                return config
    return next(iter(root.iter("configuration")), None)


def _parse_xml(project: Path) -> ET.Element | None:
    try:
        return ET.parse(project).getroot()
    except (ET.ParseError, OSError):
        # Malformed/unreadable project file: cannot derive the output path.
        return None


def iar_firmware_output(project_path: str | Path, target_name: str | None = None) -> Path | None:
    """Resolve the IAR linker output (``<ExePath>/<IlinkOutputFile>``)."""
    project = Path(project_path)
    root = _parse_xml(project)
    if root is None:
        return None
    config = _pick_configuration(root, target_name)
    if config is None:
        return None

    exe_dir: str | None = None
    out_name: str | None = None
    for settings in config.iter("settings"):
        settings_name = (settings.findtext("name") or "").strip()
        if settings_name == "General" and exe_dir is None:
            exe_dir = _first_option_state(settings, "ExePath")
        elif settings_name == "ILINK" and out_name is None:
            out_name = _first_option_state(settings, "IlinkOutputFile")

    if not out_name:
        out_name = f"{project.stem}.out"
    out_name = _expand_iar_vars(out_name, project.parent, project.stem)

    output_dir = project.parent
    if exe_dir:
        output_dir = output_dir / _expand_iar_vars(exe_dir, project.parent, project.stem)
    return output_dir / out_name


def keil_firmware_output(project_path: str | Path) -> Path | None:
    """Resolve the Keil executable image (``<OutputDirectory>/<OutputName>.axf``)."""
    project = Path(project_path)
    root = _parse_xml(project)
    if root is None:
        return None
    output_name = (root.findtext(".//TargetOption/Output/OutputName") or "").strip()
    if not output_name:
        return None
    output_dir = (root.findtext(".//TargetOption/Output/OutputDirectory") or ".").strip()
    output_dir = output_dir.replace("\\", "/").strip("/")
    return project.parent / output_dir / f"{output_name}.axf"


def collect_firmware_info(
    elf_path: str | None,
    project_path: str | None = None,
    target_name: str | None = None,
) -> dict[str, Any] | None:
    """Build the ``firmware`` result field for a finished build.

    With ``elf_path`` configured, reports that file's state (unchanged legacy
    shape). Otherwise the output path is derived from the project file; the
    result notes that elf.path is unset so the AI can chain configure_elf or
    flash_image with the reported path.
    """
    if elf_path:
        image_path = Path(elf_path)
        if not image_path.exists():
            return {"path": str(image_path), "exists": False}
        hex_path = image_path.with_suffix(".hex")
        bin_path = image_path.with_suffix(".bin")
        return {
            "path": str(image_path),
            "exists": True,
            "size_bytes": image_path.stat().st_size,
            "last_modified": image_path.stat().st_mtime,
            "hex_path": str(hex_path),
            "hex_exists": hex_path.exists(),
            "bin_path": str(bin_path),
            "bin_exists": bin_path.exists(),
        }

    derived: Path | None = None
    if project_path:
        project = Path(project_path)
        suffix = project.suffix.lower()
        if suffix == ".ewp":
            derived = iar_firmware_output(project, target_name)
        elif suffix in {".uvprojx", ".uvproj"}:
            derived = keil_firmware_output(project)
    if derived is None:
        return None

    info: dict[str, Any] = {
        "path": str(derived),
        "exists": derived.exists(),
        "elf_path_configured": False,
        "note": (
            "elf.path is not configured; this output path was derived from the "
            "build project file. Call configure_elf with it to enable symbol "
            "resolution, or pass it directly to flash_image."
        ),
    }
    if derived.exists():
        info["size_bytes"] = derived.stat().st_size
        info["last_modified"] = derived.stat().st_mtime
        for extra_suffix, key in {".hex": "hex_path", ".bin": "bin_path"}.items():
            extra = derived.with_suffix(extra_suffix)
            info[key] = str(extra)
            info[f"{extra_suffix[1:]}_exists"] = extra.exists()
    return info
