import json
from datetime import date
from unittest.mock import Mock

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from garmin_personal_api import GarminPersonalApiClient, GarminPersonalApiError, HttpError

from garmin_mcp import server


@pytest.fixture
def api(monkeypatch):
    mock = Mock(spec=GarminPersonalApiClient)
    monkeypatch.setattr(server, "_client", lambda: mock)
    return mock


@pytest.fixture
def refresh(monkeypatch):
    mock = Mock()
    monkeypatch.setattr(server, "_refresh_token", mock)
    return mock


async def call(name, **arguments):
    async with Client(server.mcp) as client:
        return await client.call_tool(name, arguments)


def _http_error(status_code):
    return HttpError(status_code=status_code, method="GET", url="https://x", response_text="")


async def test_lists_all_tools():
    async with Client(server.mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
    assert len(tools) == 23
    assert all(tool.annotations.read_only_hint for tool in tools.values())
    date_schema = tools["get_daily_steps"].input_schema["properties"]["start_date"]
    assert date_schema["format"] == "date"


async def test_no_arg_tool(api):
    api.get_user_profile_settings.return_value = {"userName": "me"}
    result = await call("get_user_profile_settings")
    assert result.data == {"userName": "me"}
    api.get_user_profile_settings.assert_called_once_with()


async def test_date_range_tool_parses_dates(api):
    api.get_daily_steps.return_value = [{"totalSteps": 1000}]
    result = await call("get_daily_steps", start_date="2026-10-01", end_date="2026-10-03")
    assert json.loads(result.content[0].text) == [{"totalSteps": 1000}]
    api.get_daily_steps.assert_called_once_with(date(2026, 10, 1), date(2026, 10, 3))


async def test_invalid_date_rejected(api):
    with pytest.raises(ToolError):
        await call("get_daily_sleep", calendar_date="yesterday")
    api.get_daily_sleep.assert_not_called()


async def test_search_activities_defaults(api):
    api.search_activities.return_value = []
    await call("search_activities")
    api.search_activities.assert_called_once_with(
        start=0, limit=20, start_date=None, end_date=None, activity_type=None
    )


async def test_menstrual_day_view_defaults_today(api):
    api.get_menstrual_cycle_day_view.return_value = {}
    await call("get_menstrual_cycle_day_view", calendar_date="2026-10-01")
    api.get_menstrual_cycle_day_view.assert_called_once_with(date(2026, 10, 1), date.today())


async def test_401_refreshes_and_retries_once(api, refresh):
    api.get_activity.side_effect = [_http_error(401), {"activityId": 5}]
    result = await call("get_activity", activity_id=5)
    assert result.data == {"activityId": 5}
    refresh.assert_called_once_with(api)
    assert api.get_activity.call_count == 2


async def test_non_401_http_error_not_retried(api, refresh):
    api.get_activity.side_effect = _http_error(404)
    with pytest.raises(ToolError, match="HTTP 404"):
        await call("get_activity", activity_id=5)
    refresh.assert_not_called()


async def test_missing_key_becomes_tool_error(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_client_instance", None)
    monkeypatch.setenv(server.KEY_FILE_ENV_VAR, str(tmp_path / "missing"))
    with pytest.raises(ToolError, match="does not exist"):
        await call("get_heart_rate_zones")


async def test_library_error_becomes_tool_error(api):
    api.get_fitness_age.side_effect = GarminPersonalApiError("boom")
    with pytest.raises(ToolError, match="boom"):
        await call("get_fitness_age", calendar_date="2026-10-01")
