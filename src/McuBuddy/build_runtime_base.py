from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import BuildConfig, ElfConfig
from .errors import ConfigurationError


class BaseBuildRuntime:
    """Shared helpers for build backends (path checks, logs, firmware info)."""

    @staticmethod
    def _resolve_build_flag(build_mode: str, incremental_flag: str, full_flag: str) -> str:
        """Map build_mode to the toolchain's build flag ('-make'/'-build', '-b'/'-r')."""
        if build_mode == "incremental":
            return incremental_flag
        if build_mode == "full":
            return full_flag
        raise ConfigurationError("build_mode must be 'incremental' or 'full'.")

    @staticmethod
    def _require_value(value: str | None, field_name: str) -> str:
        if not value:
            raise ConfigurationError(f"Missing required runtime configuration: {field_name}")
        return value

    def _require_path(self, value: str | None, field_name: str) -> Path:
        path = Path(self._require_value(value, field_name))
        if not path.exists():
            raise ConfigurationError(f"Configured path does not exist for {field_name}: {path}")
        return path

    @staticmethod
    def _resolve_log_path(configured: str | None, project_path: Path, fallback_name: str) -> Path:
        if configured:
            log_path = Path(configured)
        else:
            log_path = project_path.parent / fallback_name
        log_path.parent.mkdir(parents=True, exist_ok=True)
        return log_path

    @staticmethod
    def _read_text_if_exists(path: Path) -> str:
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    @staticmethod
    def _write_log_text(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    @staticmethod
    def _collect_firmware_info(
        elf_path: str | None,
        project_path: str | None = None,
        target_name: str | None = None,
    ) -> dict[str, Any] | None:
        from .firmware_outputs import collect_firmware_info

        return collect_firmware_info(elf_path, project_path=project_path, target_name=target_name)
