"""Shared test fixtures."""

import pytest


@pytest.fixture(autouse=True)
def _isolate_session_config_store(tmp_path, monkeypatch):
    """Redirect session-config persistence to a tmp file for every test.

    Without this, configure_*/svd_load tests would write real entries into
    the user's ~/.mcubuddy/session_config.json.
    """
    monkeypatch.setenv("MCUBUDDY_SESSION_CONFIG_STORE", str(tmp_path / "session_config.json"))
