from pathlib import Path

from McuBuddy.session import SessionState
from McuBuddy.tools.project import (
    configure_keil_project,
    configure_project,
    discover_keil_projects,
    discover_projects,
)

_IAR_EWP = (
    "<project><configuration><name>Debug</name>"
    "<settings><name>General</name>"
    "<option><name>OGChipSelectEditMenu</name><state>STM32H743II\tST STM32H743II</state></option>"
    "<option><name>ExePath</name><state>Debug\\Exe</state></option>"
    "</settings>"
    "<settings><name>ILINK</name>"
    "<option><name>IlinkOutputFile</name><state>app.out</state></option>"
    "</settings></configuration>"
    "<configuration><name>Release</name></configuration></project>"
)


def test_discover_keil_projects_reports_targets_and_outputs(tmp_path: Path) -> None:
    project_dir = tmp_path / "MDK-ARM"
    build_dir = project_dir / "Build"
    build_dir.mkdir(parents=True)
    (project_dir / "Demo.uvprojx").write_text(
        (
            "<Project><Targets><Target><TargetName>Debug</TargetName>"
            "<OutputDirectory>.\\Build\\</OutputDirectory>"
            "</Target></Targets></Project>"
        ),
        encoding="utf-8",
    )
    (project_dir / "Demo.uvoptx").write_text(
        "<Project><TargetName>Debug</TargetName><Device>VendorPart</Device></Project>",
        encoding="utf-8",
    )
    (build_dir / "Demo.axf").write_bytes(b"axf")

    result = discover_keil_projects(str(tmp_path))

    assert result["status"] == "ok"
    assert len(result["projects"]) == 1
    project = result["projects"][0]
    assert project["targets"] == ["Debug"]
    assert project["devices"] == ["VendorPart"]
    assert project["output_dirs"] == [".\\Build\\"]
    assert project["firmware_outputs"][0]["path"].endswith("Demo.axf")
    assert Path(result["root"]).is_absolute()
    assert Path(project["project_path"]).is_absolute()


def test_configure_keil_project_sets_build_and_elf_from_discovery(tmp_path: Path) -> None:
    project_dir = tmp_path / "MDK-ARM"
    objects_dir = project_dir / "Objects"
    objects_dir.mkdir(parents=True)
    (project_dir / "Demo.uvprojx").write_text(
        "<Project><TargetName>Debug</TargetName></Project>",
        encoding="utf-8",
    )
    axf = objects_dir / "Demo.axf"
    axf.write_bytes(b"axf")

    session = SessionState()
    result = configure_keil_project(
        session,
        root=str(tmp_path),
        build_path=r"C:\Keil_v5\UV4\UV4.exe",
    )

    assert result["status"] == "ok"
    assert session.config.build.project_path.endswith("Demo.uvprojx")
    assert session.config.build.target_name == "Debug"
    assert session.config.elf.path == str(axf)


def test_configure_keil_project_normalizes_explicit_relative_paths(tmp_path, monkeypatch) -> None:
    project_dir = tmp_path / "firmware"
    project_dir.mkdir()
    project = project_dir / "Demo.uvprojx"
    project.write_text("<Project><TargetName>Debug</TargetName></Project>", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    session = SessionState()
    configure_keil_project(session, project_path="firmware/Demo.uvprojx")

    assert session.config.build.project_path == str(project.resolve())


def test_discover_projects_finds_keil_and_iar(tmp_path: Path) -> None:
    keil_dir = tmp_path / "MDK-ARM"
    keil_dir.mkdir()
    (keil_dir / "Demo.uvprojx").write_text(
        "<Project><Targets><Target><TargetName>Debug</TargetName></Target></Targets></Project>",
        encoding="utf-8",
    )
    iar_dir = tmp_path / "EWARM"
    iar_dir.mkdir()
    (iar_dir / "App.ewp").write_text(_IAR_EWP, encoding="utf-8")

    result = discover_projects(str(tmp_path))

    assert result["status"] == "ok"
    assert result["keil_count"] == 1
    assert result["iar_count"] == 1
    backends = {p["backend"] for p in result["projects"]}
    assert backends == {"keil_uv4", "iar"}


def test_discover_projects_describes_iar_project(tmp_path: Path) -> None:
    iar_dir = tmp_path / "EWARM"
    exe_dir = iar_dir / "Debug" / "Exe"
    exe_dir.mkdir(parents=True)
    (iar_dir / "App.ewp").write_text(_IAR_EWP, encoding="utf-8")
    (exe_dir / "app.out").write_bytes(b"ELF")

    result = discover_projects(str(tmp_path), backend="iar")

    assert result["status"] == "ok"
    project = result["projects"][0]
    assert project["targets"] == ["Debug", "Release"]
    assert project["devices"] == ["STM32H743II"]
    debug_output = next(
        o for o in project["firmware_outputs"] if o["configuration"] == "Debug"
    )
    assert debug_output["path"].endswith("app.out")
    assert debug_output["exists"] is True


def test_configure_project_routes_iar_backend(tmp_path: Path) -> None:
    iar_dir = tmp_path / "EWARM"
    exe_dir = iar_dir / "Debug" / "Exe"
    exe_dir.mkdir(parents=True)
    (iar_dir / "App.ewp").write_text(_IAR_EWP, encoding="utf-8")
    (exe_dir / "app.out").write_bytes(b"ELF")

    session = SessionState()
    result = configure_project(
        session,
        project_path=str(iar_dir / "App.ewp"),
        build_path=r"C:\iar\IarBuild.exe",
    )

    assert result["status"] == "ok"
    assert result["summary"].startswith("Configured IAR project")
    assert session.config.build.backend == "iar"
    assert session.config.build.project_path.endswith("App.ewp")
    assert session.config.build.target_name == "Debug"
    assert session.config.elf.path.endswith("app.out")


def test_configure_project_warns_when_overwriting_session_config(tmp_path: Path) -> None:
    iar_dir = tmp_path / "EWARM"
    exe_dir = iar_dir / "Debug" / "Exe"
    exe_dir.mkdir(parents=True)
    (iar_dir / "App.ewp").write_text(_IAR_EWP, encoding="utf-8")
    (exe_dir / "app.out").write_bytes(b"ELF")

    session = SessionState()
    first = configure_project(
        session,
        project_path=str(iar_dir / "App.ewp"),
        build_path=r"C:\iar\IarBuild.exe",
    )
    assert first["status"] == "ok"
    assert "previous_config_overwritten" not in first  # first config is setup

    second = configure_project(
        session, project_path=str(iar_dir / "App.ewp"), target_name="Release"
    )

    changed = second["previous_config_overwritten"]
    assert changed["target_name"] == {"from": "Debug", "to": "Release"}
    assert "Previous configuration overwritten" in second["summary"]


def test_configure_project_infers_backend_from_suffix(tmp_path: Path) -> None:
    project = tmp_path / "App.ewp"
    project.write_text(_IAR_EWP, encoding="utf-8")

    session = SessionState()
    result = configure_project(session, project_path=str(project))

    assert result["status"] == "partial"  # build_path/elf missing -> partial
    assert session.config.build.backend == "iar"


def test_configure_project_rejects_backend_mismatch(tmp_path: Path) -> None:
    project = tmp_path / "App.ewp"
    project.write_text(_IAR_EWP, encoding="utf-8")

    result = configure_project(SessionState(), project_path=str(project), backend="keil_uv4")

    assert result["status"] == "error"
    assert "does not match" in result["summary"]
