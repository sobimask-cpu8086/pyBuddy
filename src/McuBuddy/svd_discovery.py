"""Locate a matching CMSIS-SVD file on the local machine.

The tool layer does not download anything: if no local SVD matches, the
result is handed back to the AI layer (``manual_required``) which can ask
the user, fetch the vendor SDK, or otherwise obtain the file.

Search order (first match wins):

1. Project directory (bounded walk) — most trustworthy source.
2. VS Code extensions shipping SVD data (``~/.vscode/extensions/*/data``).
3. STM32Cube firmware repository (``~/STM32Cube/Repository``).
4. Keil CMSIS packs (``~/AppData/Local/Arm/Packs``; DFP zip layout keeps
   SVDs under ``*/CMSIS/SVD``).
5. IAR Embedded Workbench install (``arm/config`` device database tree).

Chip-to-file matching follows the CMSIS convention: a trailing ``x`` in the
SVD stem is a wildcard for the part-number suffix, so ``STM32H743x.svd``
covers ``STM32H743II`` while ``STM32H743v.svd`` only matches V-variant
devices.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Iterator

from .chip_matcher import normalize_chip_name

_DEFAULT_CACHE_PATH = Path.home() / ".mcubuddy" / "svd_cache.json"

# Per-location wall-clock budgets (seconds). The whole chain must finish well
# below the ~60s MCP client timeout, so each location gets a slice and a
# location that exceeds it is reported as "timed_out" instead of blocking.
_LOCATION_BUDGET_S = {
    "project": 2.0,
    "vscode": 2.0,
    "stm32cube": 3.0,
    "keil_packs": 3.0,
    "iar": 4.0,
}

_MAX_DEPTH_BY_LOCATION: dict[str, int] = {
    "project": 4,
    "vscode": 1,
    "stm32cube": 6,
    "keil_packs": 8,
    "iar": 5,
}

_PRUNED_DIR_NAMES = {".git", ".svn", "node_modules", "__pycache__", "Middlewares"}


def svd_matches_chip(svd_stem: str, chip: str) -> bool:
    """True when an SVD file stem covers the given chip name.

    CMSIS SVD stems use ``x`` as a single-character wildcard for the
    part-number suffix, sometimes mid-stem (``STM32F103x8`` covers
    ``STM32F103C8``; ``STM32H743x`` covers ``STM32H743II``). A bare stem
    without ``x`` (``STM32H743v``) matches only its own variant.
    """
    stem = normalize_chip_name(svd_stem)
    chip_norm = normalize_chip_name(chip)
    if not stem or not chip_norm:
        return False
    parts = stem.split("x")
    pattern = r".?".join(re.escape(p) for p in parts)
    return re.fullmatch(f"{pattern}.*", chip_norm) is not None


def _iter_svd_files(root: Path, max_depth: int, deadline: float | None = None) -> Iterator[Path]:
    """Yield *.svd files under root, depth-limited, pruning heavyweight dirs.

    Stops early once ``deadline`` (monotonic clock) passes so huge trees
    cannot stall the search chain.
    """
    base_depth = len(root.parts)
    stack = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        if depth >= max_depth:
            continue
        if deadline is not None and time.monotonic() > deadline:
            return
        try:
            entries = list(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir():
                if entry.name.lower() in _PRUNED_DIR_NAMES:
                    continue
                if len(entry.parts) - base_depth < max_depth:
                    stack.append((entry, depth + 1))
            elif entry.suffix.lower() == ".svd":
                yield entry


def _location_roots(label: str, project_path: str | None) -> list[Path]:
    if label == "project":
        if project_path and Path(project_path).exists():
            return [Path(project_path).parent]
        return []
    home = Path.home()
    if label == "vscode":
        base = home / ".vscode" / "extensions"
        return sorted(base.glob("*/data")) if base.exists() else []
    if label == "stm32cube":
        base = home / "STM32Cube" / "Repository"
        return [base] if base.exists() else []
    if label == "keil_packs":
        base = home / "AppData" / "Local" / "Arm" / "Packs"
        return [base] if base.exists() else []
    if label == "iar":
        roots: list[Path] = []
        for env_key in ("ProgramFiles", "ProgramFiles(x86)"):
            program_files = os.environ.get(env_key)
            if not program_files:
                continue
            iar_root = Path(program_files) / "IAR Systems"
            if iar_root.exists():
                roots.extend(sorted(p / "arm" / "config" for p in iar_root.iterdir() if p.is_dir()))
        return [r for r in roots if r.exists()]
    return []


def _load_cache(cache_path: Path) -> dict[str, Any]:
    try:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_cache(cache_path: Path, cache: dict[str, Any]) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except OSError:
        pass  # cache is best-effort; resolution still works without it


def lookup_cached_svd(chip: str, cache_path: Path | None = None) -> dict[str, Any] | None:
    """Return the remembered SVD path for a chip, or None.

    Entries whose file disappeared (stale) are dropped on sight so the
    search chain takes over again — the cache self-heals.
    """
    if not chip:
        return None
    cache_path = cache_path or _DEFAULT_CACHE_PATH
    cache = _load_cache(cache_path)
    entry = cache.get(normalize_chip_name(chip))
    if not isinstance(entry, dict) or not entry.get("path"):
        return None
    path = Path(entry["path"])
    if not path.is_file() or not svd_matches_chip(path.stem, chip):
        cache.pop(normalize_chip_name(chip), None)
        _save_cache(cache_path, cache)
        return None
    return {"path": str(path), "source": "cache"}


def record_cached_svd(chip: str, path: str, source: str, cache_path: Path | None = None) -> None:
    """Remember a working chip → SVD mapping so later sessions skip the search."""
    if not chip:
        return
    cache_path = cache_path or _DEFAULT_CACHE_PATH
    cache = _load_cache(cache_path)
    cache[normalize_chip_name(chip)] = {"path": path, "source": source}
    _save_cache(cache_path, cache)


def resolve_svd(
    target: str,
    project_path: str | None = None,
    extra_labels: dict[str, list[Path]] | None = None,
    cache_path: Path | None = None,
) -> dict[str, Any]:
    """Search the local machine for an SVD matching the target chip.

    Order: remembered cache (L0) → project dir → VS Code extensions →
    STM32Cube repository → Keil packs → IAR install. ``extra_labels``
    overrides the default root directories per location label and
    ``cache_path`` overrides the persistence file (test seams). Returns
    ``{"status": "ok", "path": ..., "source": <label>}`` on a hit, otherwise
    ``{"status": "manual_required", "tried_locations": [...]}`` so the AI
    layer can decide how to obtain the file (download, ask user, ...).
    """
    cached = lookup_cached_svd(target, cache_path)
    if cached is not None:
        return {"status": "ok", **cached}

    if not normalize_chip_name(target):
        return {
            "status": "manual_required",
            "tried_locations": [],
            "hint": (
                "Probe target is not configured, so there is no chip name to "
                "match. Call configure_probe first, then svd_load()."
            ),
        }

    extra = extra_labels or {}
    tried: list[dict[str, str]] = []
    for label in ("project", "vscode", "stm32cube", "keil_packs", "iar"):
        # Explicit empty list means "search nothing" (test isolation).
        roots = extra[label] if label in extra else _location_roots(label, project_path)
        if not roots:
            tried.append({"location": label, "status": "not_installed"})
            continue
        budget = _LOCATION_BUDGET_S[label]
        if budget <= 0:
            # A non-positive budget means "no scanning allowed" for this
            # location (test seam); report it without touching the disk.
            tried.append({"location": label, "status": "timed_out"})
            continue
        deadline = time.monotonic() + budget
        match: Path | None = None
        timed_out = False
        for root in roots:
            for svd_path in _iter_svd_files(root, _MAX_DEPTH_BY_LOCATION[label], deadline):
                if svd_matches_chip(svd_path.stem, target):
                    match = svd_path
                    break
            if match is not None:
                break
        if deadline is not None and time.monotonic() > deadline:
            timed_out = True
        if match is not None:
            return {"status": "ok", "path": str(match), "source": label}
        tried.append({"location": label, "status": "timed_out" if timed_out else "no_match"})

    return {
        "status": "manual_required",
        "tried_locations": tried,
        "hint": (
            "No SVD found on this machine. Obtain the SVD for this chip "
            "(vendor SDK, CMSIS pack download, or "
            "https://github.com/posborne/cmsis-svd-data), then call "
            "svd_load(svd_path=...) with the file path."
        ),
    }
