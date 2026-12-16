import pytest

from garmin_mcp import server


@pytest.fixture(autouse=True)
def no_real_sleep(monkeypatch):
    """Request pacing and rate-limit waits must not slow the tests down."""
    monkeypatch.setattr(server, "_sleep", lambda seconds: None)
