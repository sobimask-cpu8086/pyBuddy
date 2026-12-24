from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from .build_runtime_base import BaseBuildRuntime
from .config import BuildConfig, ElfConfig
from .errors import ConfigurationError


class IarBuildRuntime(BaseBuildRuntime):
    """IAR IarBuild command-line build runtime (build only; flash via probe backends)."""

    def build(
        self,
        build: BuildConfig,
        elf: ElfConfig,
        timeout_seconds: int = 120,
        build_mode: str = "incremental",
    ) -> dict[str, Any]:
        build_path = self._require_path(build.build_path, "build.build_path")
        project_path = self._require_project_file(build.project_path)
        target_name = self._require_value(build.target_name, "build.target_name")
        log_path = self._resolve_log_path(build.build_log_path, project_path, "McuBuddy_build.log")

        # '-make' compiles only changed sources; '-build' forces a clean full rebuild.
        command = [
            str(build_path),
            str(project_path),
            self._resolve_build_flag(build_mode, "-make", "-build"),
            target_name,
        ]
        try:
            completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            return {
                "status": "error",
                "summary": f"IarBuild timed out after {timeout_seconds}s.",
                "hint": (
                    "Large IAR builds need more time: retry build_project with a larger "
                    "timeout_seconds (e.g. 900 for full rebuilds of several hundred files)."
                ),
                "command": command,
                "timeout_seconds": timeout_seconds,
            }
        build_output = completed.stdout.strip()
        self._write_log_text(log_path, build_output)
        firmware = self._collect_firmware_info(elf.path, str(project_path), target_name)

        build_ok = self._build_succeeded(completed.returncode, build_output)
        return {
            "status": "ok" if build_ok else "error",
            "summary": self._summarize_build(completed.returncode, build_output),
            "build_mode": build_mode,
            "command": command,
            "returncode": completed.returncode,
            "build_log_path": str(log_path),
            "build_log": build_output,
            "firmware": firmware,
            "stdout": build_output,
            "stderr": completed.stderr.strip(),
        }

    def flash(
        self,
        build: BuildConfig,
        elf: ElfConfig,
        timeout_seconds: int = 120,
    ) -> dict[str, Any]:
        return {
            "status": "error",
            "summary": (
                "IAR command-line flash download is not supported by IarBuild. "
                "Build the firmware first, then flash it through a probe backend "
                "(e.g. flash_image with the pyocd or jlink probe backend)."
            ),
            "hint": "Call build_project, configure an ELF, then use flash_image via the probe backend.",
        }

    @staticmethod
    def _require_project_file(value: str | None) -> Path:
        project_path = Path(value or "")
        if not value:
            raise ConfigurationError("Missing required runtime configuration: build.project_path")
        if not project_path.exists():
            raise ConfigurationError(
                f"Configured path does not exist for build.project_path: {project_path}"
            )
        if project_path.suffix.lower() != ".ewp":
            raise ConfigurationError(
                "IarBuild requires the .ewp project file, not a workspace: "
                f"{project_path}. Locate the .ewp next to the .eww and configure that path."
            )
        return project_path

    @staticmethod
    def _build_succeeded(returncode: int, build_output: str) -> bool:
        # IarBuild exit codes: 0 = success, 1 = completed with warnings, >= 2 = errors.
        if returncode >= 2:
            return False
        if "Total number of errors: 0" in build_output:
            return True
        return returncode in (0, 1)

    @staticmethod
    def _summarize_build(returncode: int, build_output: str) -> str:
        if IarBuildRuntime._build_succeeded(returncode, build_output):
            if returncode == 1:
                return "IarBuild completed with warnings (return code 1)."
            return "IarBuild completed successfully."
        if returncode >= 2:
            return "IarBuild reported errors."
        return f"IarBuild finished with return code {returncode}; verify the build output."
