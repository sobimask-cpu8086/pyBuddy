import json

import pytest

from McuBuddy.svd_discovery import (
    lookup_cached_svd,
    record_cached_svd,
    resolve_svd,
    svd_matches_chip,
)


@pytest.mark.parametrize(
    ("stem", "chip", "expected"),
    [
        ("STM32H743x", "STM32H743II", True),   # trailing x = suffix wildcard
        ("STM32H743x", "STM32H743", True),
        ("STM32H743v", "STM32H743II", False),  # v variant is not a wildcard
        ("STM32H743v", "STM32H743V", True),
        ("stm32f103x8", "STM32F103C8T6", True),  # case + suffix insensitive
        ("PY32F030x8", "PY32F030x8", True),
        ("n32h7xx", "N32H735", True),
        ("STM32F4", "STM32H743II", False),
        ("", "STM32H743", False),
        ("STM32H743x", "", False),
    ],
)
def test_svd_matches_chip(stem: str, chip: str, expected: bool) -> None:
    assert svd_matches_chip(stem, chip) is expected


def _write_svd(root, stem: str) -> None:
    path = root / f"{stem}.svd"
    path.write_text("<device/>", encoding="utf-8")


_ALL_LABELS = ("project", "vscode", "stm32cube", "keil_packs", "iar")


def _isolated_labels(**overrides) -> dict:
    """Force global search locations to be empty (never scan the real machine)
    while keeping the project label driven by the ``project_path`` argument."""
    labels = {label: [] for label in _ALL_LABELS if label != "project"}
    labels.update(overrides)
    return labels


def test_resolve_svd_prefers_project_dir(tmp_path) -> None:
    project = tmp_path / "proj" / "demo.ewp"
    project.parent.mkdir()
    project.write_text("<project/>", encoding="utf-8")
    _write_svd(project.parent, "STM32H743x")
    elsewhere = tmp_path / "vscode" / "ext1" / "data"
    elsewhere.mkdir(parents=True)
    _write_svd(elsewhere, "STM32H743x")

    result = resolve_svd("STM32H743II", project_path=str(project),
                         extra_labels=_isolated_labels(vscode=[elsewhere]),
                         cache_path=tmp_path / "cache.json")

    assert result["status"] == "ok"
    assert result["source"] == "project"
    assert result["path"].startswith(str(project.parent))


def test_resolve_svd_falls_back_to_local_locations(tmp_path) -> None:
    data_dir = tmp_path / "vscode" / "ext1" / "data"
    data_dir.mkdir(parents=True)
    _write_svd(data_dir, "STM32H743x")

    result = resolve_svd("STM32H743II", extra_labels=_isolated_labels(vscode=[data_dir]),
                         cache_path=tmp_path / "cache.json")

    assert result["status"] == "ok"
    assert result["source"] == "vscode"
    assert result["path"].endswith("STM32H743x.svd")


def test_resolve_svd_reports_manual_required(tmp_path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    result = resolve_svd("STM32H743II", extra_labels=_isolated_labels(vscode=[empty]),
                         cache_path=tmp_path / "cache.json")

    assert result["status"] == "manual_required"
    assert any(loc["location"] == "vscode" and loc["status"] == "no_match"
               for loc in result["tried_locations"])
    assert "svd_load" in result["hint"]


def test_resolve_svd_respects_depth_limit(tmp_path) -> None:
    data_dir = tmp_path / "vscode" / "ext1" / "data"
    deep = data_dir / "a" / "b"
    deep.mkdir(parents=True)
    _write_svd(deep, "STM32H743x")

    result = resolve_svd("STM32H743II", extra_labels=_isolated_labels(vscode=[data_dir]),
                         cache_path=tmp_path / "cache.json")

    # vscode depth limit is 1; the file sits 3 levels deep -> no match
    assert result["status"] == "manual_required"


def test_cached_svd_short_circuits_resolution(tmp_path) -> None:
    cache = tmp_path / "cache.json"
    svd_file = tmp_path / "kept" / "STM32H743x.svd"
    svd_file.parent.mkdir()
    svd_file.write_text("<device/>", encoding="utf-8")
    record_cached_svd("STM32H743II", str(svd_file), source="manual", cache_path=cache)

    result = resolve_svd("STM32H743II", extra_labels=_isolated_labels(), cache_path=cache)

    assert result["status"] == "ok"
    assert result["source"] == "cache"
    assert result["path"] == str(svd_file)


def test_stale_cache_entry_self_heals(tmp_path) -> None:
    cache = tmp_path / "cache.json"
    record_cached_svd("STM32H743II", str(tmp_path / "gone.svd"), source="manual", cache_path=cache)

    result = resolve_svd("STM32H743II", extra_labels=_isolated_labels(), cache_path=cache)

    assert result["status"] == "manual_required"
    assert json.loads(cache.read_text(encoding="utf-8")) == {}
    assert lookup_cached_svd("STM32H743II", cache_path=cache) is None


def test_cache_ignores_mismatched_chip(tmp_path) -> None:
    cache = tmp_path / "cache.json"
    svd_file = tmp_path / "other" / "STM32H743v.svd"
    svd_file.parent.mkdir()
    svd_file.write_text("<device/>", encoding="utf-8")
    record_cached_svd("STM32H743II", str(svd_file), source="manual", cache_path=cache)

    # entry exists but the file is the V-variant: cache must not serve it
    assert lookup_cached_svd("STM32H743II", cache_path=cache) is None


def test_location_timeout_is_reported_not_fatal(tmp_path, monkeypatch) -> None:
    import McuBuddy.svd_discovery as sd

    data_dir = tmp_path / "vscode" / "ext1" / "data"
    data_dir.mkdir(parents=True)
    _write_svd(data_dir, "STM32H743x")
    monkeypatch.setitem(sd._LOCATION_BUDGET_S, "vscode", 0.0)

    result = resolve_svd("STM32H743II", extra_labels=_isolated_labels(vscode=[data_dir]),
                         cache_path=tmp_path / "cache.json")

    assert result["status"] == "manual_required"
    assert {"location": "vscode", "status": "timed_out"} in result["tried_locations"]


def test_empty_target_fails_fast_without_scanning(tmp_path) -> None:
    result = resolve_svd("", extra_labels=_isolated_labels(),
                         cache_path=tmp_path / "cache.json")

    assert result["status"] == "manual_required"
    assert result["tried_locations"] == []
    assert "configure_probe" in result["hint"]
