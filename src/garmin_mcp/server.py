"""FastMCP server exposing the Garmin Connect Personal API."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from datetime import date
from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from garmin_personal_api import (
    GarminPersonalApiClient,
    GarminPersonalApiError,
    HttpError,
    PersonalApiAuthenticator,
    resolve_api_key,
)

from ._version import __version__

KEY_FILE_ENV_VAR = "GARMIN_MCP_KEY_FILE"
READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}

mcp = FastMCP("Garmin Connect", version=__version__)

_lock = threading.Lock()
_api_key: str | None = None
_auth: PersonalApiAuthenticator | None = None
_client_instance: GarminPersonalApiClient | None = None


def _client() -> GarminPersonalApiClient:
    """Return the shared client, resolving the key and bearer token on first use."""
    global _api_key, _auth, _client_instance
    with _lock:
        if _client_instance is None:
            _api_key = resolve_api_key(key_file=os.environ.get(KEY_FILE_ENV_VAR))
            _auth = PersonalApiAuthenticator()
            token = _auth.obtain_token(_api_key)
            _client_instance = GarminPersonalApiClient(token.access_token)
        return _client_instance


def _refresh_token(client: GarminPersonalApiClient) -> None:
    """Force a new bearer token, e.g. after a revoked token returned 401."""
    with _lock:
        if _auth is None or _api_key is None:
            raise GarminPersonalApiError("Garmin client is not initialized")
        token = _auth.obtain_token(_api_key, force_refresh=True)
        client.update_bearer_token(token.access_token)


def _call(method: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Invoke a client method, retrying once on 401 and mapping errors to ToolError."""
    try:
        client = _client()
        bound = getattr(client, method.__name__)
        try:
            return bound(*args, **kwargs)
        except HttpError as exc:
            if exc.status_code != 401:
                raise
            _refresh_token(client)
            return bound(*args, **kwargs)
    except GarminPersonalApiError as exc:
        raise ToolError(str(exc)) from exc


C = GarminPersonalApiClient


# Profile and settings


@mcp.tool(annotations=READ_ONLY)
def get_user_profile_settings() -> Any:
    """Return the current user's profile settings."""
    return _call(C.get_user_profile_settings)


@mcp.tool(annotations=READ_ONLY)
def get_heart_rate_zones() -> Any:
    """Return the current user's heart rate zones."""
    return _call(C.get_heart_rate_zones)


# Inclusive date ranges


@mcp.tool(annotations=READ_ONLY)
def get_daily_steps(start_date: date, end_date: date) -> Any:
    """Return daily step statistics for an inclusive calendar date range."""
    return _call(C.get_daily_steps, start_date, end_date)


@mcp.tool(annotations=READ_ONLY)
def get_daily_stress(start_date: date, end_date: date) -> Any:
    """Return daily stress statistics for an inclusive calendar date range."""
    return _call(C.get_daily_stress, start_date, end_date)


@mcp.tool(annotations=READ_ONLY)
def get_daily_hydration(start_date: date, end_date: date) -> Any:
    """Return daily hydration statistics for an inclusive calendar date range."""
    return _call(C.get_daily_hydration, start_date, end_date)


@mcp.tool(annotations=READ_ONLY)
def get_daily_summaries(start_date: date, end_date: date) -> Any:
    """Return daily summaries (steps, calories, heart rate, etc.) for an inclusive date range.

    Use the same start and end date for a single day.
    """
    return _call(C.get_daily_summaries, start_date, end_date)


@mcp.tool(annotations=READ_ONLY)
def get_daily_sleep_summaries(start_date: date, end_date: date) -> Any:
    """Return daily sleep summaries for an inclusive calendar date range."""
    return _call(C.get_daily_sleep_summaries, start_date, end_date)


@mcp.tool(annotations=READ_ONLY)
def get_daily_body_battery(start_date: date, end_date: date, chunks: int | None = None) -> Any:
    """Return daily Body Battery data for an inclusive calendar date range."""
    return _call(C.get_daily_body_battery, start_date, end_date, chunks=chunks)


@mcp.tool(annotations=READ_ONLY)
def get_daily_hrv_summaries(start_date: date, end_date: date) -> Any:
    """Return daily heart rate variability (HRV) summaries for an inclusive date range."""
    return _call(C.get_daily_hrv_summaries, start_date, end_date)


@mcp.tool(annotations=READ_ONLY)
def get_wellness_activity_summaries(start_date: date, end_date: date) -> Any:
    """Return wellness activity summaries for an inclusive calendar date range."""
    return _call(C.get_wellness_activity_summaries, start_date, end_date)


@mcp.tool(annotations=READ_ONLY)
def get_weight_measurements(start_date: date, end_date: date) -> Any:
    """Return all weight measurements for an inclusive calendar date range."""
    return _call(C.get_weight_measurements, start_date, end_date)


@mcp.tool(annotations=READ_ONLY)
def get_effective_weight_goals(start_date: date, end_date: date) -> Any:
    """Return effective weight goals for an inclusive calendar date range."""
    return _call(C.get_effective_weight_goals, start_date, end_date)


# Single calendar date


@mcp.tool(annotations=READ_ONLY)
def get_daily_sleep(calendar_date: date) -> Any:
    """Return detailed sleep data for a calendar date."""
    return _call(C.get_daily_sleep, calendar_date)


@mcp.tool(annotations=READ_ONLY)
def get_daily_heart_rate(calendar_date: date) -> Any:
    """Return daily heart rate data for a calendar date."""
    return _call(C.get_daily_heart_rate, calendar_date)


@mcp.tool(annotations=READ_ONLY)
def get_daily_hrv(calendar_date: date) -> Any:
    """Return heart rate variability (HRV) summary and readings for a calendar date."""
    return _call(C.get_daily_hrv, calendar_date)


@mcp.tool(annotations=READ_ONLY)
def get_daily_spo2(calendar_date: date) -> Any:
    """Return daily SpO2 and acclimation data for a calendar date."""
    return _call(C.get_daily_spo2, calendar_date)


@mcp.tool(annotations=READ_ONLY)
def get_fitness_age(calendar_date: date) -> Any:
    """Return fitness age data for a calendar date."""
    return _call(C.get_fitness_age, calendar_date)


@mcp.tool(annotations=READ_ONLY)
def get_daily_food_logs(calendar_date: date) -> Any:
    """Return nutrition food logs for a calendar date."""
    return _call(C.get_daily_food_logs, calendar_date)


@mcp.tool(annotations=READ_ONLY)
def get_menstrual_cycle_summary(calendar_date: date) -> Any:
    """Return menstrual-cycle summary data for a calendar date."""
    return _call(C.get_menstrual_cycle_summary, calendar_date)


@mcp.tool(annotations=READ_ONLY)
def get_menstrual_cycle_day_view(calendar_date: date, today_date: date | None = None) -> Any:
    """Return the menstrual-cycle day view for a calendar date.

    today_date defaults to the current date.
    """
    return _call(C.get_menstrual_cycle_day_view, calendar_date, today_date or date.today())


# Activities


@mcp.tool(annotations=READ_ONLY)
def search_activities(
    start: int = 0,
    limit: int = 20,
    start_date: date | None = None,
    end_date: date | None = None,
    activity_type: str | None = None,
) -> Any:
    """Return summarized activities, newest first, matching the optional filters.

    Use start/limit to page through results; activity_type is a Garmin type key
    such as "running" or "cycling".
    """
    return _call(
        C.search_activities,
        start=start,
        limit=limit,
        start_date=start_date,
        end_date=end_date,
        activity_type=activity_type,
    )


@mcp.tool(annotations=READ_ONLY)
def get_activity(activity_id: int) -> Any:
    """Return the summary and details for an activity ID."""
    return _call(C.get_activity, activity_id)


@mcp.tool(annotations=READ_ONLY)
def get_activity_workouts(activity_id: int) -> Any:
    """Return workouts associated with an activity ID."""
    return _call(C.get_activity_workouts, activity_id)
