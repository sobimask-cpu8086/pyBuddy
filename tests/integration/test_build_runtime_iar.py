"""Tests for the IAR IarBuild runtime backend."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from McuBuddy.build_runtime_iar import IarBuildRuntime
from McuBuddy.config import BuildConfig, ElfConfig
from McuBuddy.errors import ConfigurationError
from McuBuddy.session import SessionState, create_build_backend
from McuBuddy.tools.configuration import configure_build


def _iar_config(tmp_path: Path) -> tuple[BuildConfig, ElfConfig]:
    iarbuild_path = tmp_path / "IarBuild.exe"
    iarbuild_path.write_text("", encoding="utf-8")
    project_path = tmp_path / "firmware.ewp"
    project_path.write_text("", encoding="utf-8")
    elf_path = tmp_path / "firmware.out"
    elf_path.write_text("", encoding="utf-8")
    build = BuildConfig(
        backend="iar",
        build_path=str(iarbuild_path),
        project_path=str(project_path),
        target_name="Debug",
    )
    elf = ElfConfig(path=str(elf_path))
    return build, elf


def test_iar_build_succeeds_on_returncode_zero(tmp_path: Path, monkeypatch) -> None:
    build, elf = _iar_config(tmp_path)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, "Total number of errors: 0", ""
        ),
    )
    result = IarBuildRuntime().build(build, elf)
    assert result["status"] == "ok"
    assert "IarBuild completed successfully" in result["summary"]
    assert Path(result["build_log_path"]).read_text(encoding="utf-8").startswith("Total number")


def test_iar_build_accepts_warning_returncode(tmp_path: Path, monkeypatch) -> None:
    build, elf = _iar_config(tmp_path)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, "", ""),
    )
    result = IarBuildRuntime().build(build, elf)
    assert result["status"] == "ok"
    assert "warnings" in result["summary"]


def test_iar_build_fails_on_error_returncode(tmp_path: Path, monkeypatch) -> None:
    build, elf = _iar_config(tmp_path)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 2, "Total number of errors: 3", ""
        ),
    )
    result = IarBuildRuntime().build(build, elf)
    assert result["status"] == "error"
    assert "errors" in result["summary"]


def test_iar_build_defaults_to_incremental_make(tmp_path: Path, monkeypatch) -> None:
    build, elf = _iar_config(tmp_path)
    captured: dict = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        return subprocess.CompletedProcess(command, 0, "Total number of errors: 0", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = IarBuildRuntime().build(build, elf)

    assert result["status"] == "ok"
    assert "-make" in captured["command"]
    assert "-build" not in captured["command"]
    assert result["build_mode"] == "incremental"


def test_iar_build_full_mode_uses_build_flag(tmp_path: Path, monkeypatch) -> None:
    build, elf = _iar_config(tmp_path)
    captured: dict = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        return subprocess.CompletedProcess(command, 0, "Total number of errors: 0", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = IarBuildRuntime().build(build, elf, build_mode="full")

    assert result["status"] == "ok"
    assert "-build" in captured["command"]
    assert result["build_mode"] == "full"


def test_iar_build_rejects_unknown_build_mode(tmp_path: Path) -> None:
    build, elf = _iar_config(tmp_path)
    with pytest.raises(ConfigurationError, match="build_mode"):
        IarBuildRuntime().build(build, elf, build_mode="magic")


def test_iar_build_rejects_workspace_file(tmp_path: Path) -> None:
    build, elf = _iar_config(tmp_path)
    build.project_path = str(Path(build.project_path or "").with_suffix(".eww"))
    Path(build.project_path).write_text("", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="\\.ewp"):
        IarBuildRuntime().build(build, elf)


def test_iar_flash_reports_unsupported(tmp_path: Path) -> None:
    build, elf = _iar_config(tmp_path)
    result = IarBuildRuntime().flash(build, elf)
    assert result["status"] == "error"
    assert "flash_image" in result["hint"]


def test_create_build_backend_selects_by_name() -> None:
    from McuBuddy.build_runtime_keil import KeilBuildRuntime

    assert isinstance(create_build_backend("iar"), IarBuildRuntime)
    assert isinstance(create_build_backend("keil_uv4"), KeilBuildRuntime)
    assert isinstance(create_build_backend(None), KeilBuildRuntime)


def test_configure_build_rebuilds_service_backend_at_runtime() -> None:
    session = SessionState()
    from McuBuddy.build_runtime_keil import KeilBuildRuntime

    assert isinstance(session.services.build, KeilBuildRuntime)
    configure_build(
        session,
        backend="iar",
        build_path=r"C:\IAR\common\bin\IarBuild.exe",
        project_path=r"d:\demo\firmware.ewp",
        target_name="Debug",
    )
    assert isinstance(session.services.build, IarBuildRuntime)
