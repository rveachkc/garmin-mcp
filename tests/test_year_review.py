from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from garmin_personal_api import GarminPersonalApiClient, GarminPersonalApiError

from garmin_mcp import server, year_review


@pytest.fixture
def api(monkeypatch):
    fake = SimpleNamespace(client=Mock(spec=GarminPersonalApiClient), refresh=Mock())
    monkeypatch.setattr(server, "_session", lambda: fake)
    return fake.client


def _activity(day, type_key="road_biking", **extra):
    return {
        "activityName": f"{type_key} on {day}",
        "startTimeLocal": f"{day} 12:00:00",
        "activityType": {"typeKey": type_key},
        "distance": 10_000.0,
        "duration": 3600.0,
        "elevationGain": 100.0,
        "calories": 500.0,
        **extra,
    }


def test_date_chunks_cover_range_without_gaps():
    chunks = list(year_review.date_chunks(date(2026, 1, 1), date(2026, 3, 1)))
    assert chunks[0] == (date(2026, 1, 1), date(2026, 1, 28))
    assert chunks[-1][1] == date(2026, 3, 1)
    for (_, end), (start, _) in zip(chunks, chunks[1:], strict=False):
        assert (start - end).days == 1


def test_summarize_activities():
    activities = [
        _activity("2026-01-03"),
        _activity("2026-01-04", distance=50_000.0),
        _activity("2026-01-05"),
        _activity("2026-02-10", "walking", distance=2_000.0),
        _activity(
            "2026-02-11",
            "virtual_ride",
            activityName="Zwift - Loop in France",
            manufacturer="ZWIFT",
        ),
    ]
    summary = year_review.summarize_activities(activities, date(2026, 1, 1), date(2026, 2, 28))
    assert summary["count"] == 5
    assert summary["active_days"] == 5
    assert summary["longest_streak"] == {"days": 3, "start": "2026-01-03", "end": "2026-01-05"}
    assert summary["totals"]["distance"] == {"km": 82.0, "mi": 51.0}
    assert summary["totals"]["elevation_gain"] == {"m": 500, "ft": 1640}
    assert summary["sports"][0]["type"] == "road_biking"
    assert summary["cycling"]["count"] == 4
    assert summary["virtual"]["names"] == ["Zwift - Loop in France"]
    assert summary["virtual"]["sources"] == {"ZWIFT": 1}
    assert summary["sources"] == {"UNKNOWN": 4, "ZWIFT": 1}
    assert [m["month"] for m in summary["months"]] == ["Jan", "Feb"]
    assert summary["weekdays"]["Sat"] == 1
    assert summary["records"]["longest_distance"]["distance"]["km"] == 50.0
    assert summary["records"]["fastest_ride"] is None


def test_summarize_activities_empty():
    assert year_review.summarize_activities([], date(2026, 1, 1), date(2026, 1, 2)) == {"count": 0}


def test_summarize_steps():
    days = [
        {"calendarDate": "2026-01-01", "totalSteps": 4000, "totalDistance": 3000, "stepGoal": 5000},
        {"calendarDate": "2026-01-02", "totalSteps": 8000, "totalDistance": 6000, "stepGoal": 5000},
    ]
    summary = year_review.summarize_steps(days)
    assert summary["total"] == 12000
    assert summary["daily_average"] == 6000
    assert summary["goal_days"] == 1
    assert summary["best_day"] == {"date": "2026-01-02", "steps": 8000}


def test_summarize_sleep_bedtime_wraps_midnight():
    # Local timestamps are stored as if UTC: 22:30 -> 06:30 and 00:30 -> 07:30.
    nights = [
        {
            "calendarDate": "2026-01-02",
            "sleepTimeSeconds": 8 * 3600,
            "sleepStartTimestampLocal": 1767306600000,
            "sleepEndTimestampLocal": 1767335400000,
            "deepSleepSeconds": 3600,
        },
        {
            "calendarDate": "2026-01-03",
            "sleepTimeSeconds": 6 * 3600,
            "sleepStartTimestampLocal": 1767400200000,
            "sleepEndTimestampLocal": 1767425400000,
        },
    ]
    summary = year_review.summarize_sleep(nights)
    assert summary["average_hours"] == 7.0
    assert summary["nights_7h_plus"] == 1
    assert summary["typical_bedtime"] == "23:30"
    assert summary["typical_wake_time"] == "07:00"
    assert summary["average_stage_minutes"]["deep"] == 30


def test_summarize_wellness():
    dailies = [
        {
            "calendarDate": "2026-01-01",
            "heartRate": {"restingValue": 60},
            "intensityMinutes": {"moderate": 30, "vigorous": 10},
            "stress": {"avgLevel": 30},
            "bodyBattery": {"maxValue": 100},
        },
        {
            "calendarDate": "2026-02-01",
            "heartRate": {"restingValue": 56},
            "stress": {"avgLevel": -1},
        },
    ]
    summary = year_review.summarize_wellness(dailies)
    assert summary["resting_hr_monthly_average"] == {"Jan": 60, "Feb": 56}
    assert summary["resting_hr_lowest_day"] == {"date": "2026-02-01", "bpm": 56}
    assert summary["intensity_minutes"]["total"] == 50
    assert summary["average_stress"] == 30
    assert summary["body_battery"]["days_reaching_100"] == 1


def test_fitness_age_leaves_out_body_composition():
    payload = {
        "chronologicalAge": 43,
        "fitnessAge": 43.62,
        "achievableFitnessAge": 37.15,
        "components": {
            "bodyFat": {"value": 30.2},
            "vigorousDaysAvg": {"value": 0.8, "targetValue": 3},
        },
    }
    summary = year_review.summarize_fitness_age(payload)
    assert summary["fitness_age"] == 43.6
    assert "bodyFat" not in summary["activity_levers"]
    assert summary["activity_levers"]["vigorousDaysAvg"]["targetValue"] == 3


async def test_year_in_review_tool(api):
    api.get_user_profile_settings.return_value = {"measurementSystem": "metric", "timeZone": "UTC"}
    api.search_activities.return_value = [_activity("2026-01-03")]
    api.get_daily_steps.side_effect = [[{"calendarDate": "2026-01-01", "totalSteps": 100}], []]
    api.get_daily_sleep_summaries.side_effect = GarminPersonalApiError("no sleep")
    api.get_daily_summaries.side_effect = [{"data": [{"calendarDate": "2026-01-01"}]}, {"data": []}]
    api.get_fitness_age.return_value = None

    async with Client(server.mcp) as client:
        result = await client.call_tool(
            "get_year_in_review", {"year": 2026, "end_date": "2026-02-15"}
        )
    data = result.structured_content
    assert data["profile"]["measurementSystem"] == "metric"
    assert data["activities"]["count"] == 1
    assert data["steps"]["total"] == 100
    assert data["wellness"]["days"] == 1
    assert data["unavailable"] == {"sleep": "no sleep"}
    assert api.get_daily_steps.call_args_list == [
        call(date(2026, 1, 1), date(2026, 1, 28)),
        call(date(2026, 1, 29), date(2026, 2, 15)),
    ]
    api.get_fitness_age.assert_called_once_with(date(2026, 2, 15))


async def test_year_in_review_rejects_end_before_start(api):
    with pytest.raises(ToolError, match="before the start"):
        async with Client(server.mcp) as client:
            await client.call_tool("get_year_in_review", {"year": 2026, "end_date": "2025-12-31"})


async def test_recap_skill_is_served():
    async with Client(server.mcp) as client:
        uris = {str(r.uri) for r in await client.list_resources()}
        assert "skill://garmin-recap/SKILL.md" in uris
        content = await client.read_resource("skill://garmin-recap/SKILL.md")
    assert "get_year_in_review" in content[0].text
    assert "## 7. Offer a custom title" in content[0].text
    assert "skill://garmin-recap/SKILL.md" in server.mcp.instructions


def _empty_year(api):
    api.get_user_profile_settings.return_value = {"measurementSystem": "metric"}
    api.search_activities.return_value = [_activity("2026-01-03", activityId=1)]
    api.get_daily_steps.return_value = []
    api.get_daily_sleep_summaries.return_value = []
    api.get_daily_summaries.return_value = {"data": []}
    api.get_fitness_age.return_value = None


async def test_year_in_review_sections_fetch_only_what_is_asked(api):
    _empty_year(api)
    async with Client(server.mcp) as client:
        result = await client.call_tool(
            "get_year_in_review",
            {"year": 2026, "end_date": "2026-01-10", "sections": ["steps", "sleep"]},
        )
    data = result.structured_content
    assert "steps" in data and "sleep" in data
    assert "activities" not in data and "wellness" not in data
    api.search_activities.assert_not_called()
    api.get_daily_summaries.assert_not_called()


async def test_year_in_review_devices_section_alone(api):
    _empty_year(api)
    api.download_activity.side_effect = GarminPersonalApiError("gone")
    async with Client(server.mcp) as client:
        result = await client.call_tool(
            "get_year_in_review",
            {"year": 2026, "end_date": "2026-01-10", "sections": ["devices"]},
        )
    data = result.structured_content
    assert data["devices"][0]["device"] == "Unknown device"
    assert "activities" not in data
    api.get_daily_steps.assert_not_called()


async def test_year_in_review_rejects_unknown_section(api):
    with pytest.raises(ToolError):
        async with Client(server.mcp) as client:
            await client.call_tool("get_year_in_review", {"year": 2026, "sections": ["weight"]})
