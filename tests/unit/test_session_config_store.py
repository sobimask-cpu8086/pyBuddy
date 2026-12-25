"""Session config persistence tests (build/elf/svd/probe across restarts)."""

import json

from McuBuddy.config import RuntimeConfig
from McuBuddy.session import SessionState
from McuBuddy.session_config_store import apply_snapshot, save_snapshot


def _configured_session(tmp_path) -> SessionState:
    session = SessionState()
    build_ewp = tmp_path / "M1D.ewp"
    build_ewp.write_text("<project/>", encoding="utf-8")
    elf = tmp_path / "M1D.out"
    elf.write_bytes(b"\x7fELF")
    svd = tmp_path / "stm32h743.svd"
    svd.write_text("<device/>", encoding="utf-8")
    iarbuild = tmp_path / "iarbuild.exe"
    iarbuild.write_text("", encoding="utf-8")

    session.config.build.project_path = str(build_ewp)
    session.config.build.backend = "iar"
    session.config.build.build_path = str(iarbuild)
    session.config.build.target_name = "Release"
    session.config.elf.path = str(elf)
    session.config.svd.path = str(svd)
    session.config.probe.target = "STM32H743II"
    session.config.probe.backend = "jlink"
    return session


def test_save_and_apply_roundtrip(tmp_path) -> None:
    store = tmp_path / "session_config.json"
    session = _configured_session(tmp_path)
    saved = save_snapshot(session, store_path=store)
    assert saved["saved"] is True

    fresh = SessionState()
    result = apply_snapshot(fresh, store_path=store)

    assert result["restored"] is True
    assert result["stale_dropped"] == []
    assert fresh.config.build.backend == "iar"
    assert fresh.config.build.target_name == "Release"
    assert fresh.config.elf.path == session.config.elf.path
    assert fresh.config.svd.path == session.config.svd.path
    assert fresh.config.probe.target == "STM32H743II"
    assert fresh.config.probe.backend == "jlink"


def test_stale_paths_are_dropped_not_restored(tmp_path) -> None:
    store = tmp_path / "session_config.json"
    session = _configured_session(tmp_path)
    save_snapshot(session, store_path=store)

    # delete the artifacts the snapshot points at
    (tmp_path / "M1D.out").unlink()
    (tmp_path / "stm32h743.svd").unlink()

    fresh = SessionState()
    result = apply_snapshot(fresh, store_path=store)

    assert result["restored"] is True
    assert sorted(result["stale_dropped"]) == ["elf.path", "svd.path"]
    assert fresh.config.elf.path is None
    assert fresh.config.svd.path is None
    # build paths still exist, so they survive
    assert fresh.config.build.backend == "iar"


def test_unknown_project_gets_no_snapshot(tmp_path) -> None:
    store = tmp_path / "session_config.json"
    store.write_text(json.dumps({}), encoding="utf-8")

    fresh = SessionState()
    result = apply_snapshot(fresh, store_path=store)

    assert result["restored"] is False
    assert "no snapshot" in result["reason"]


def test_fresh_session_restores_most_recent_snapshot(tmp_path) -> None:
    store = tmp_path / "session_config.json"
    session = _configured_session(tmp_path)
    save_snapshot(session, store_path=store)

    # a fresh session has no project_path yet -> falls back to the newest entry
    fresh = SessionState()
    result = apply_snapshot(fresh, store_path=store)

    assert result["restored"] is True
    assert fresh.config.build.project_path == session.config.build.project_path
    assert fresh.config.build.target_name == "Release"


def test_two_projects_do_not_overwrite_each_other(tmp_path) -> None:
    store = tmp_path / "session_config.json"
    session_a = _configured_session(tmp_path)
    save_snapshot(session_a, store_path=store)

    other = tmp_path / "other" / "B.ewp"
    other.parent.mkdir()
    other.write_text("<project/>", encoding="utf-8")
    session_b = SessionState()
    session_b.config.build.project_path = str(other)
    session_b.config.build.backend = "keil_uv4"
    save_snapshot(session_b, store_path=store)

    data = json.loads(store.read_text(encoding="utf-8"))
    assert len(data) == 2
    assert data[next(iter(data))]["build"]["backend"] == "iar"
    restored = SessionState()
    restored.config.build.project_path = str(other)
    apply_snapshot(restored, store_path=store)
    assert restored.config.build.backend == "keil_uv4"
