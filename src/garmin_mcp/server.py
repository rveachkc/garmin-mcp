"""FastMCP server exposing the Garmin Connect Personal API."""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import anyio.to_thread
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AccessToken, TokenVerifier
from fastmcp.server.dependencies import get_access_token
from garmin_personal_api import (
    GarminPersonalApiClient,
    GarminPersonalApiError,
    HttpError,
    PersonalApiAuthenticator,
    resolve_api_key,
)

from ._version import __version__

KEY_FILE_ENV_VAR = "GARMIN_MCP_KEY_FILE"
TOKEN_DIR_ENV_VAR = "GARMIN_MCP_TOKEN_DIR"
DEFAULT_TOKEN_DIR = "~/.cache/garmin-mcp/tokens"
SESSION_IDLE_SECONDS = 60 * 60
READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}

_LOGGER = logging.getLogger(__name__)


@dataclass
class _Session:
    """A Garmin client and authenticator bound to one user's API key."""

    api_key: str
    auth: PersonalApiAuthenticator
    client: GarminPersonalApiClient
    last_used: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def refresh(self) -> None:
        """Force a new bearer token, e.g. after a revoked token returned 401."""
        with self.lock:
            token = self.auth.obtain_token(self.api_key, force_refresh=True)
            self.client.update_bearer_token(token.access_token)

    def close(self) -> None:
        self.client.close()
        self.auth.close()


_lock = threading.Lock()
_sessions: dict[str, _Session] = {}


def _fingerprint(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()


def _token_dir() -> Path:
    path = Path(os.environ.get(TOKEN_DIR_ENV_VAR, DEFAULT_TOKEN_DIR)).expanduser()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _session_for(api_key: str, *, remote: bool) -> _Session:
    """Return the cached session for a key, creating it and evicting idle ones as needed.

    Remote (HTTP) users each get their own bearer-token cache file so they cannot
    overwrite one another's tokens; the local stdio user keeps the library default.
    """
    fingerprint = _fingerprint(api_key)
    now = time.monotonic()
    with _lock:
        for key, idle in list(_sessions.items()):
            if key != fingerprint and now - idle.last_used > SESSION_IDLE_SECONDS:
                del _sessions[key]
                idle.close()
        session = _sessions.get(fingerprint)
        if session is not None:
            session.last_used = now
            return session

    # Exchange the key outside the lock so one slow login does not block other users.
    if remote:
        auth = PersonalApiAuthenticator(
            bearer_token_cache_file=_token_dir() / f"{fingerprint}.json"
        )
    else:
        auth = PersonalApiAuthenticator()
    try:
        token = auth.obtain_token(api_key)
    except BaseException:
        auth.close()
        raise
    created = _Session(api_key, auth, GarminPersonalApiClient(token.access_token))

    with _lock:
        session = _sessions.setdefault(fingerprint, created)
        session.last_used = time.monotonic()
    if session is not created:
        created.close()
    return session


def _session() -> _Session:
    """Return the caller's session: the HTTP bearer key if present, else the local key."""
    access_token = get_access_token()
    if access_token is not None:
        return _session_for(access_token.token, remote=True)
    api_key = resolve_api_key(key_file=os.environ.get(KEY_FILE_ENV_VAR))
    return _session_for(api_key, remote=False)


class GarminKeyVerifier(TokenVerifier):
    """Accept a Garmin Personal API key as the HTTP bearer token.

    A key is valid if Garmin exchanges it for a bearer token. The resulting session
    is cached, so later requests with the same key do not contact Garmin.
    """

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            await anyio.to_thread.run_sync(lambda: _session_for(token, remote=True))
        except HttpError as exc:
            if 400 <= exc.status_code < 500:
                _LOGGER.info("Rejected Garmin API key (HTTP %s)", exc.status_code)
                return None
            raise
        except GarminPersonalApiError as exc:
            _LOGGER.info("Rejected Garmin API key: %s", exc)
            return None
        return AccessToken(token=token, client_id=_fingerprint(token)[:16], scopes=[])


mcp = FastMCP("Garmin Connect", version=__version__, auth=GarminKeyVerifier())


def _call(method: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Invoke a client method, retrying once on 401 and mapping errors to ToolError."""
    try:
        session = _session()
        bound = getattr(session.client, method.__name__)
        try:
            return bound(*args, **kwargs)
        except HttpError as exc:
            if exc.status_code != 401:
                raise
            session.refresh()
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
