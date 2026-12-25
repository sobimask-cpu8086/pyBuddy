"""Persist per-project session configuration across server restarts.

``configure_build`` / ``configure_elf`` / ``configure_probe`` / ``svd_load``
save a snapshot after every successful call; ``create_default_session``
restores the snapshot for the current project before creating services.
This replaces the earlier SVD-only cache: one mechanism now persists
build, ELF, SVD, and probe identity together.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_DEFAULT_STORE_PATH = Path.home() / ".mcubuddy" / "session_config.json"

# Sections restored onto the config, each validated for stale paths.
_PATH_FIELDS = {
    "build": ("build_path", "project_path"),
    "elf": ("path",),
    "svd": ("path",),
}


def _store_path(store_path: Path | None) -> Path:
    return store_path or _DEFAULT_STORE_PATH


def project_key(session: Any) -> str | None:
    project_path = session.config.build.project_path
    if not project_path:
        return None
    return str(Path(project_path).expanduser().resolve()).lower()


def _read_store(store_path: Path | None) -> dict[str, Any]:
    try:
        return json.loads(_store_path(store_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_store(store_path: Path | None, store: dict[str, Any]) -> None:
    try:
        path = _store_path(store_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(store, indent=2), encoding="utf-8")
    except OSError:
        pass  # persistence is best-effort; the session still works without it


def save_snapshot(session: Any, store_path: Path | None = None) -> dict[str, Any]:
    """Store build/elf/svd/probe config for the current project."""
    key = project_key(session)
    if not key:
        return {"saved": False, "reason": "no project_path configured"}
    store = _read_store(store_path)
    store[key] = {
        "build": session.config.build.model_dump(),
        "elf": session.config.elf.model_dump(),
        "svd": session.config.svd.model_dump(),
        "probe": session.config.probe.model_dump(),
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }
    _write_store(store_path, store)
    return {"saved": True, "project_key": key}


def apply_snapshot(session: Any, store_path: Path | None = None) -> dict[str, Any]:
    """Restore the stored snapshot onto the session config before services exist.

    Stale path entries (files that no longer exist) are dropped so the
    session starts clean instead of failing later on missing files.
    """
    key = project_key(session)
    store = _read_store(store_path)
    if not key:
        # Fresh session: no project configured yet, so fall back to the most
        # recently saved snapshot (the last project worked on). Restoring the
        # build section also restores project_path, so later saves are keyed
        # to the same project again.
        candidates = {
            k: v
            for k, v in store.items()
            if isinstance(v, dict) and isinstance(v.get("build"), dict) and v["build"].get("project_path")
        }
        if not candidates:
            return {"restored": False, "reason": "no snapshot available"}
        key = max(candidates, key=lambda k: candidates[k].get("saved_at", ""))
    entry = store.get(key)
    if not isinstance(entry, dict):
        return {"restored": False, "reason": "no snapshot for project"}

    dropped: list[str] = []
    skipped: list[str] = []
    for section in ("build", "elf", "svd", "probe"):  # build first: restores project_path
        payload = entry.get(section)
        if not isinstance(payload, dict):
            continue
        try:
            submodel = getattr(session.config, section)
            stale = [
                field
                for field in _PATH_FIELDS.get(section, ())
                if payload.get(field) and not Path(payload[field]).exists()
            ]
            for field in stale:
                payload = {**payload, field: None}
                dropped.append(f"{section}.{field}")
            setattr(session.config, section, type(submodel)(**payload))
        except Exception:
            # The store is external state (hand-edited or written by another
            # code version); skip an incompatible section instead of failing
            # server startup, which runs apply_snapshot at import time.
            skipped.append(section)

    return {"restored": True, "project_key": key, "stale_dropped": dropped, "skipped": skipped}
