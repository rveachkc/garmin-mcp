import io
import zipfile
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from garmin_fit_sdk import Encoder
from garmin_personal_api import GarminPersonalApiClient

from garmin_mcp import devices, server, year_review

EDGE_530, FR245, ZWIFT = 3121, 3076, 0


def _download(manufacturer="garmin", product=EDGE_530):
    """An activity download: a ZIP holding a FIT file with only a file_id message."""
    encoder = Encoder()
    encoder.write_mesg(
        {"mesg_num": 0, "type": "activity", "manufacturer": manufacturer, "product": product}
    )
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("1_ACTIVITY.fit", encoder.close())
    return archive.getvalue()


@pytest.mark.parametrize(
    ("product", "name"),
    [
        ("edge_530", "Edge 530"),
        ("fr245", "Forerunner 245"),
        ("fr170_music", "Forerunner 170 Music"),
        ("fenix7_pro_solar", "fēnix 7 Pro Solar"),
        ("vivoactive5", "vívoactive 5"),
        ("venu3s", "Venu 3S"),
        ("epix_gen2", "epix (Gen 2)"),
        ("instinctE_40mm", "instinctE 40mm"),
    ],
)
def test_product_display_name(product, name):
    assert devices.product_display_name(product) == name


def test_device_from_garmin_download():
    assert devices.device_from_download(_download()) == {
        "manufacturer": "Garmin",
        "product_id": EDGE_530,
        "product": "edge_530",
        "display_name": "Garmin Edge 530",
    }


def test_device_from_third_party_download():
    device = devices.device_from_download(_download("zwift", ZWIFT))
    assert device["display_name"] == "Zwift"
    assert device["product"] is None


def test_download_without_fit_file():
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("activity.gpx", "<gpx/>")
    assert devices.device_from_download(archive.getvalue())["display_name"] is None


def test_summarize_devices():
    activities = [
        {"activityId": 1, "startTimeLocal": "2026-03-01 10:00:00", "distance": 1000.0},
        {"activityId": 2, "startTimeLocal": "2026-01-01 10:00:00", "distance": 1000.0},
        {"activityId": 3, "startTimeLocal": "2026-02-01 10:00:00"},
        {"activityId": 4, "startTimeLocal": "2026-02-02 10:00:00"},
    ]
    found = {
        1: {"display_name": "Garmin Edge 530", "product": "edge_530"},
        2: {"display_name": "Garmin Edge 530", "product": "edge_530"},
        3: {"display_name": "Zwift"},
    }
    rows = year_review.summarize_devices(activities, found)
    assert [(r["device"], r["count"]) for r in rows] == [
        ("Garmin Edge 530", 2),
        ("Zwift", 1),
        ("Unknown device", 1),
    ]
    assert rows[0]["first"] == "2026-01-01"
    assert rows[0]["last"] == "2026-03-01"
    assert rows[0]["distance"] == {"km": 2.0, "mi": 1.2}


@pytest.fixture
def session(monkeypatch):
    fake = SimpleNamespace(client=Mock(spec=GarminPersonalApiClient), refresh=Mock(), devices={})
    monkeypatch.setattr(server, "_session", lambda: fake)
    return fake


async def call(name, **arguments):
    async with Client(server.mcp) as client:
        return await client.call_tool(name, arguments)


async def test_activity_device_is_cached(session):
    session.client.download_activity.return_value = _download(product=FR245)
    for _ in range(2):
        result = await call("get_activity_device", activity_id=7)
        assert result.structured_content["display_name"] == "Garmin Forerunner 245"
    session.client.download_activity.assert_called_once_with(7)


async def test_activity_device_bad_file(session):
    session.client.download_activity.return_value = b"not a zip"
    with pytest.raises(ToolError, match="Could not read the activity file"):
        await call("get_activity_device", activity_id=7)


async def test_activity_devices_counts_per_device(session):
    session.client.search_activities.return_value = [
        {"activityId": i, "startTimeLocal": f"2026-01-0{i} 10:00:00"} for i in (1, 2, 3)
    ]
    downloads = {1: _download(), 2: _download(), 3: _download("zwift", ZWIFT)}

    def download(activity_id):
        if activity_id == 3:
            return b"broken"
        return downloads[activity_id]

    session.client.download_activity.side_effect = download
    result = await call("get_activity_devices", start_date="2026-01-01", end_date="2026-01-31")
    data = result.structured_content
    assert data["activities"] == 3
    assert [(d["device"], d["count"]) for d in data["devices"]] == [
        ("Garmin Edge 530", 2),
        ("Unknown device", 1),
    ]
    assert list(data["unreadable_activities"]) == ["3"]
    session.client.search_activities.assert_called_once_with(
        start=0,
        limit=100,
        start_date=server.date(2026, 1, 1),
        end_date=server.date(2026, 1, 31),
        activity_type=None,
        activity_sub_type=None,
    )


async def test_activity_devices_by_sub_type(session):
    session.client.search_activities.return_value = []
    await call(
        "get_activity_devices",
        start_date="2026-01-01",
        end_date="2026-01-31",
        activity_type="running",
        activity_sub_type="trail_running",
    )
    filters = session.client.search_activities.call_args.kwargs
    assert filters["activity_type"] == "running"
    assert filters["activity_sub_type"] == "trail_running"


async def test_activity_devices_rejects_reversed_range(session):
    with pytest.raises(ToolError, match="before start_date"):
        await call("get_activity_devices", start_date="2026-02-01", end_date="2026-01-01")


async def test_year_in_review_with_devices(session):
    api = session.client
    api.get_user_profile_settings.return_value = {}
    api.search_activities.return_value = [
        {
            "activityId": 1,
            "activityName": "Long ride",
            "startTimeLocal": "2026-01-03 10:00:00",
            "activityType": {"typeKey": "road_biking"},
            "distance": 50_000.0,
            "duration": 7200.0,
        }
    ]
    api.get_daily_steps.return_value = []
    api.get_daily_sleep_summaries.return_value = []
    api.get_daily_summaries.return_value = {"data": []}
    api.get_fitness_age.return_value = None
    api.download_activity.return_value = _download()

    result = await call(
        "get_year_in_review", year=2026, end_date="2026-01-10", include_devices=True
    )
    data = result.structured_content
    assert data["devices"][0] == {
        **data["devices"][0],
        "device": "Garmin Edge 530",
        "count": 1,
    }
    assert data["activities"]["records"]["longest_distance"]["device"] == "Garmin Edge 530"


async def test_year_in_review_skips_devices_by_default(session):
    api = session.client
    api.get_user_profile_settings.return_value = {}
    api.search_activities.return_value = []
    api.get_daily_steps.return_value = []
    api.get_daily_sleep_summaries.return_value = []
    api.get_daily_summaries.return_value = {"data": []}
    api.get_fitness_age.return_value = None
    result = await call("get_year_in_review", year=2026, end_date="2026-01-10")
    assert "devices" not in result.structured_content
    api.download_activity.assert_not_called()
