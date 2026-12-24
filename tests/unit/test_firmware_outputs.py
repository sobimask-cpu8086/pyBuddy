import subprocess

from McuBuddy.build_runtime_iar import IarBuildRuntime
from McuBuddy.firmware_outputs import (
    collect_firmware_info,
    iar_firmware_output,
    keil_firmware_output,
)

EWP_TEMPLATE = """<?xml version="1.0" encoding="utf-8"?>
<project>
    <configuration>
        <name>Release</name>
        <settings>
            <name>General</name>
            <option>
                <name>ExePath</name>
                <state>$PROJ_DIR$\\Release\\Exe</state>
            </option>
        </settings>
        <settings>
            <name>ILINK</name>
            <option>
                <name>IlinkOutputFile</name>
                <state>$PROJ_FNAME$.out</state>
            </option>
        </settings>
    </configuration>
    <configuration>
        <name>Debug</name>
        <settings>
            <name>General</name>
            <option>
                <name>ExePath</name>
                <state>Debug\\Exe</state>
            </option>
        </settings>
        <settings>
            <name>ILINK</name>
            <option>
                <name>IlinkOutputFile</name>
                <state>app.out</state>
            </option>
        </settings>
    </configuration>
</project>
"""


def _write_ewp(tmp_path):
    ewp = tmp_path / "demo.ewp"
    ewp.write_text(EWP_TEMPLATE, encoding="utf-8")
    return ewp


def test_iar_output_resolves_target_configuration(tmp_path) -> None:
    ewp = _write_ewp(tmp_path)
    out = iar_firmware_output(ewp, "Debug")
    assert out == tmp_path / "Debug" / "Exe" / "app.out"


def test_iar_output_expands_proj_vars_for_default_target(tmp_path) -> None:
    ewp = _write_ewp(tmp_path)
    # No target given -> first configuration (Release), with $PROJ_DIR$/$PROJ_FNAME$.
    out = iar_firmware_output(ewp)
    assert out == tmp_path / "Release" / "Exe" / "demo.out"


def test_iar_output_missing_target_falls_back_to_first(tmp_path) -> None:
    ewp = _write_ewp(tmp_path)
    out = iar_firmware_output(ewp, "NoSuchConfig")
    assert out is not None
    assert "Release" in str(out)


def test_keil_output_from_uvprojx(tmp_path) -> None:
    uvprojx = tmp_path / "demo.uvprojx"
    uvprojx.write_text(
        "<Root><Targets><Target><TargetOption>"
        "<Output><OutputName>fw</OutputName><OutputDirectory>.\\Obj\\</OutputDirectory>"
        "</Output></TargetOption></Target></Targets></Root>",
        encoding="utf-8",
    )
    assert keil_firmware_output(uvprojx) == tmp_path / "Obj" / "fw.axf"


def test_collect_firmware_info_derives_from_project(tmp_path) -> None:
    ewp = _write_ewp(tmp_path)
    out = tmp_path / "Debug" / "Exe" / "app.out"
    out.parent.mkdir(parents=True)
    out.write_bytes(b"ELF...")

    info = collect_firmware_info(None, project_path=str(ewp), target_name="Debug")

    assert info["path"] == str(out)
    assert info["exists"] is True
    assert info["size_bytes"] == 6
    assert info["elf_path_configured"] is False
    assert "configure_elf" in info["note"]
    assert info["hex_exists"] is False
    assert info["bin_exists"] is False


def test_collect_firmware_info_reports_missing_derived_output(tmp_path) -> None:
    ewp = _write_ewp(tmp_path)
    info = collect_firmware_info(None, project_path=str(ewp), target_name="Debug")
    assert info["exists"] is False


def test_collect_firmware_info_keeps_configured_elf_path(tmp_path) -> None:
    elf = tmp_path / "fw.elf"
    elf.write_bytes(b"ELF")
    info = collect_firmware_info(str(elf), project_path=str(_write_ewp(tmp_path)))
    assert info["path"] == str(elf)
    assert info["exists"] is True
    assert "elf_path_configured" not in info


def test_iar_build_result_carries_derived_firmware(tmp_path, monkeypatch) -> None:
    ewp = _write_ewp(tmp_path)
    (tmp_path / "Debug" / "Exe").mkdir(parents=True)
    (tmp_path / "Debug" / "Exe" / "app.out").write_bytes(b"ELF")
    build = type("BuildConfig", (), {})()
    (tmp_path / "IarBuild.exe").write_text("")
    build.build_path = str(tmp_path / "IarBuild.exe")
    build.project_path = str(ewp)
    build.target_name = "Debug"
    build.build_log_path = None
    elf = type("ElfConfig", (), {})()
    elf.path = None

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, "Total number of errors: 0", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = IarBuildRuntime().build(build, elf)

    assert result["status"] == "ok"
    assert result["firmware"]["exists"] is True
    assert result["firmware"]["path"].endswith("app.out")
