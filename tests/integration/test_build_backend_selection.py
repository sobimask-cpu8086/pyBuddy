"""Tests for build backend selection: ask-when-unconfigured behavior (step 1)."""

from __future__ import annotations

from McuBuddy.session import SessionState
from McuBuddy.tools.build import build_project, flash_firmware
from McuBuddy.tools.configuration import build_config_status, configure_build


def test_build_config_status_unconfigured_returns_needs_input() -> None:
    session = SessionState()
    status = build_config_status(session)
    assert status["status"] == "needs_input"
    assert "backend" in status["missing"]
    assert "keil_uv4" in status["options"]
    assert "iar" in status["options"]
    assert "hint" in status


def test_configure_build_rejects_unknown_backend() -> None:
    session = SessionState()
    result = configure_build(session, backend="gcc")
    assert result["status"] == "error"
    assert session.config.build.backend is None


def test_configure_build_rejects_project_extension_mismatch() -> None:
    session = SessionState()
    result = configure_build(
        session,
        backend="iar",
        build_path=r"C:\IAR\common\bin\IarBuild.exe",
        project_path=r"d:\demo\firmware.uvprojx",
    )
    assert result["status"] == "error"
    assert "ewp" in result["summary"]


def test_configure_build_accepts_iar_project() -> None:
    session = SessionState()
    result = configure_build(
        session,
        backend="iar",
        build_path=r"C:\IAR\common\bin\IarBuild.exe",
        project_path=r"d:\demo\firmware.ewp",
        target_name="Debug",
    )
    assert result["status"] == "ok"
    assert session.config.build.backend == "iar"
    assert session.config.build.build_path == r"C:\IAR\common\bin\IarBuild.exe"
    assert session.config.build.project_path.lower() == r"d:\demo\firmware.ewp"


def test_build_config_status_ok_after_full_configuration() -> None:
    session = SessionState()
    configure_build(
        session,
        backend="keil_uv4",
        build_path=r"C:\Keil_v5\UV4\UV4.exe",
        project_path=r"d:\demo\firmware.uvprojx",
        target_name="Debug",
    )
    status = build_config_status(session)
    assert status["status"] == "ok"
    assert status["backend"] == "keil_uv4"


def test_build_config_status_reports_partial_configuration() -> None:
    session = SessionState()
    configure_build(session, backend="iar")
    status = build_config_status(session)
    assert status["status"] == "needs_input"
    assert "build_path" in status["missing"]
    assert "project_path" in status["missing"]


def test_build_project_needs_input_before_configuration() -> None:
    session = SessionState()
    result = build_project(session)
    assert result["status"] == "needs_input"
    assert result["build_setup"]["status"] == "needs_input"


def test_flash_firmware_needs_input_before_configuration() -> None:
    session = SessionState()
    result = flash_firmware(session, confirm=True)
    assert result["status"] == "needs_input"
    assert result["build_setup"]["status"] == "needs_input"
