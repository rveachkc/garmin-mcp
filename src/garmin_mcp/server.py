"""FastMCP server exposing the Garmin Connect Personal API."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import threading
import time
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Literal

import anyio.to_thread
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AccessToken, TokenVerifier
from fastmcp.server.dependencies import get_access_token
from fastmcp.skills.provider import SkillsDirectoryProvider
from garmin_personal_api import (
    GarminPersonalApiClient,
    GarminPersonalApiError,
    HttpError,
    PersonalApiAuthenticator,
    resolve_api_key,
)

from . import devices, year_review
from ._version import __version__

KEY_FILE_ENV_VAR = "GARMIN_MCP_KEY_FILE"
TOKEN_DIR_ENV_VAR = "GARMIN_MCP_TOKEN_DIR"
DEFAULT_TOKEN_DIR = "~/.cache/garmin-mcp/tokens"
SESSION_IDLE_SECONDS = 60 * 60
READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}
SKILLS_DIR = Path(__file__).parent / "skills"
SERVER_INFO_URI = "garmin://server/info"
# The installed distributions whose versions the server-info resource reports.
REPORTED_PACKAGES = (
    "rv-garmin-mcp",
    "fastmcp",
    "garmin-connect-personal-api-python",
    "garmin-fit-sdk",
)
DEVICE_WORKERS = 4
MAX_DEVICE_ACTIVITIES = 1000
RATE_LIMIT_RETRIES = 3
RATE_LIMIT_DEFAULT_WAIT = 60.0
RATE_LIMIT_MAX_WAIT = 90.0
# Garmin allows about 100 requests a minute per user. Spacing each user's requests
# at least this far apart keeps long jobs (a year summary, device lookups) under that
# limit, so the HTTP 429 retries below are only a backstop.
REQUEST_INTERVAL = 0.6
_sleep = time.sleep
_monotonic = time.monotonic


@dataclass
class _Pacer:
    """Spaces one user's Garmin requests at least `interval` seconds apart."""

    interval: float = REQUEST_INTERVAL
    lock: threading.Lock = field(default_factory=threading.Lock)
    next_at: float = 0.0

    def wait(self) -> None:
        with self.lock:
            now = _monotonic()
            delay = self.next_at - now
            self.next_at = max(now, self.next_at) + self.interval
        if delay > 0:
            _sleep(delay)


INSTRUCTIONS = """\
Read-only access to the user's Garmin Connect data.

Skills: this server ships skills as resources. Before doing a task a skill covers,
read its SKILL.md and follow it.
- skill://garmin-recap/SKILL.md: build a Garmin Recap, a slide deck of the user's
  year. Use it when the user asks for a recap, wrapped, year in review, year of
  sport, yearly summary or similar.
"""

_LOGGER = logging.getLogger(__name__)


@dataclass
class _Session:
    """A Garmin client and authenticator bound to one user's API key."""

    api_key: str
    auth: PersonalApiAuthenticator
    client: GarminPersonalApiClient
    last_used: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)
    devices: dict[int, dict[str, Any]] = field(default_factory=dict)
    pacer: _Pacer = field(default_factory=_Pacer)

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


mcp = FastMCP(
    "Garmin Connect",
    version=__version__,
    auth=GarminKeyVerifier(),
    instructions=INSTRUCTIONS,
)
mcp.add_provider(SkillsDirectoryProvider([SKILLS_DIR]))


def _installed_version(package: str) -> str | None:
    try:
        return version(package)
    except PackageNotFoundError:
        return None


@mcp.resource(
    SERVER_INFO_URI,
    name="server_info",
    title="Server versions",
    mime_type="application/json",
    annotations={"readOnlyHint": True},
)
def server_info() -> dict[str, Any]:
    """Versions of this server, FastMCP, the Garmin SDKs and Python, as installed.

    These are the versions the running process loaded at startup. A package that is
    not installed is reported as null.
    """
    return {
        "packages": {package: _installed_version(package) for package in REPORTED_PACKAGES},
        "python": platform.python_version(),
    }


def _call(method: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Invoke a client method, retrying once on 401 and mapping errors to ToolError."""
    try:
        session = _session()
    except GarminPersonalApiError as exc:
        raise ToolError(str(exc)) from exc
    return _call_on(session, method, *args, **kwargs)


def _retry_after(exc: HttpError) -> float:
    """Seconds Garmin asks us to wait after HTTP 429, from its JSON body."""
    try:
        seconds = float(json.loads(exc.response_text).get("retryInSeconds"))
    except ValueError, TypeError, AttributeError:
        seconds = RATE_LIMIT_DEFAULT_WAIT
    return min(max(seconds, 1.0), RATE_LIMIT_MAX_WAIT)


def _call_on(session: _Session, method: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Like _call, for a session already looked up.

    Spaces the session's requests REQUEST_INTERVAL apart, retries once after a 401
    with a fresh token, and waits out Garmin's rate limit (HTTP 429) up to
    RATE_LIMIT_RETRIES times. Worker threads must use this: they do
    not inherit the request context that _session() reads the HTTP caller's key from.
    """
    bound = getattr(session.client, method.__name__)
    pacer = getattr(session, "pacer", None)
    refreshed = False
    waits = 0
    while True:
        if pacer is not None:
            pacer.wait()
        try:
            return bound(*args, **kwargs)
        except HttpError as exc:
            if exc.status_code == 401 and not refreshed:
                refreshed = True
                try:
                    session.refresh()
                except GarminPersonalApiError as refresh_exc:
                    raise ToolError(str(refresh_exc)) from refresh_exc
                continue
            if exc.status_code == 429 and waits < RATE_LIMIT_RETRIES:
                waits += 1
                wait = _retry_after(exc)
                _LOGGER.info("Garmin rate limit reached; retrying in %.0f s", wait)
                _sleep(wait)
                continue
            raise ToolError(str(exc)) from exc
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
def get_daily_vo2_max(start_date: date, end_date: date, sports: list[str] | None = None) -> Any:
    """Return daily VO2 max estimates for an inclusive calendar date range.

    Only days with an estimate are included, and the result is empty if there are none.
    Each day has a "generic" and a "cycling" estimate, either of which can be null; its
    sport is the activity it came from. sports optionally keeps only estimates from
    those FIT SDK sports, such as "RUNNING", "WALKING" or "CYCLING".
    """
    return _call(C.get_daily_vo2_max, start_date, end_date, sport=sports)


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
def get_activity_types() -> Any:
    """Return Garmin's activity types, each with its key and parent key.

    Use it to find values for the activity_type and activity_sub_type filters: a type
    without a parent is an activity_type, and one with a parent is an
    activity_sub_type of that parent.
    """
    return _call(C.get_activity_types)


@mcp.tool(annotations=READ_ONLY)
def search_activities(
    start: int = 0,
    limit: int = 20,
    start_date: date | None = None,
    end_date: date | None = None,
    activity_type: str | None = None,
    activity_sub_type: str | None = None,
) -> Any:
    """Return summarized activities, newest first, matching the optional filters.

    Use start/limit to page through results. activity_type is a parent type key such
    as "running" or "cycling", and activity_sub_type is one of its child keys;
    get_activity_types lists both. Garmin rejects a child key passed as activity_type.
    """
    return _call(
        C.search_activities,
        start=start,
        limit=limit,
        start_date=start_date,
        end_date=end_date,
        activity_type=activity_type,
        activity_sub_type=activity_sub_type,
    )


@mcp.tool(annotations=READ_ONLY)
def get_activity(activity_id: int) -> Any:
    """Return the summary and details for an activity ID."""
    return _call(C.get_activity, activity_id)


@mcp.tool(annotations=READ_ONLY)
def get_activity_workouts(activity_id: int) -> Any:
    """Return workouts associated with an activity ID."""
    return _call(C.get_activity_workouts, activity_id)


# Devices


def _device_for(session: _Session, activity_id: int) -> dict[str, Any]:
    """The recording device of one activity, cached on the user's session."""
    cache = getattr(session, "devices", None)
    if cache is not None and activity_id in cache:
        return cache[activity_id]
    device = devices.device_from_download(_call_on(session, C.download_activity, activity_id))
    if cache is not None:
        cache[activity_id] = device
    return device


def _devices_for(activities: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """Look up the devices of many activities, a few downloads at a time.

    An activity whose file cannot be read maps to an entry with an "error" key.
    """
    session = _session()

    def lookup(activity_id: int) -> dict[str, Any]:
        try:
            return _device_for(session, activity_id)
        except Exception as exc:  # one bad file must not sink the whole summary
            return {"display_name": None, "error": str(exc) or type(exc).__name__}

    ids = [a["activityId"] for a in activities if a.get("activityId")]
    with ThreadPoolExecutor(max_workers=DEVICE_WORKERS) as pool:
        return dict(zip(ids, pool.map(lookup, ids), strict=True))


def _activities_with_devices(
    start: date,
    end: date,
    activity_type: str | None = None,
    activity_sub_type: str | None = None,
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    activities = _fetch_activities(
        start, end, activity_type=activity_type, activity_sub_type=activity_sub_type
    )
    if len(activities) > MAX_DEVICE_ACTIVITIES:
        raise ToolError(
            f"{len(activities)} activities in range; device lookup is limited to "
            f"{MAX_DEVICE_ACTIVITIES}. Use a shorter range."
        )
    return activities, _devices_for(activities)


@mcp.tool(annotations=READ_ONLY)
def get_activity_device(activity_id: int) -> dict[str, Any]:
    """Return the device that recorded an activity, read from its original FIT file.

    Gives manufacturer, product_id, product (FIT SDK key, e.g. edge_530) and
    display_name (e.g. "Garmin Edge 530"), the form Garmin's brand guidelines ask for
    in attributions.
    """
    try:
        return _device_for(_session(), activity_id)
    except (GarminPersonalApiError, zipfile.BadZipFile) as exc:
        raise ToolError(f"Could not read the activity file: {exc}") from exc


@mcp.tool(annotations=READ_ONLY)
def get_activity_devices(
    start_date: date,
    end_date: date,
    activity_type: str | None = None,
    activity_sub_type: str | None = None,
) -> dict[str, Any]:
    """Return the number of activities recorded by each device in an inclusive date range.

    Each device row has its activity count, hours, distance (km and mi), first and
    last use, and activity types. This downloads every activity's original file, so
    it takes about 2 minutes per 100 activities; results are cached per session.
    The activity_type and activity_sub_type filters work as in search_activities.
    """
    if end_date < start_date:
        raise ToolError("end_date is before start_date")
    activities, found = _activities_with_devices(
        start_date, end_date, activity_type, activity_sub_type
    )
    errors = {aid: d["error"] for aid, d in found.items() if d.get("error")}
    return {
        "start_date": start_date,
        "end_date": end_date,
        "activities": len(activities),
        "devices": year_review.summarize_devices(activities, found),
        "unreadable_activities": errors,
    }


# Year in review


def _fetch_chunked(method: Callable[..., Any], start: date, end: date) -> list[Any]:
    """Call a date-range method in chunks the API accepts and flatten the results."""
    rows: list[Any] = []
    for chunk_start, chunk_end in year_review.date_chunks(start, end):
        result = _call(method, chunk_start, chunk_end)
        if isinstance(result, dict) and "data" in result:
            result = result["data"]
        if isinstance(result, list):
            rows.extend(result)
        elif result:
            rows.append(result)
    return rows


def _fetch_activities(
    start: date,
    end: date,
    page_size: int = 100,
    activity_type: str | None = None,
    activity_sub_type: str | None = None,
) -> list[Any]:
    activities: list[Any] = []
    while True:
        page = _call(
            C.search_activities,
            start=len(activities),
            limit=page_size,
            start_date=start,
            end_date=end,
            activity_type=activity_type,
            activity_sub_type=activity_sub_type,
        )
        activities.extend(page or [])
        if not page or len(page) < page_size:
            return activities


def _profile_units() -> dict[str, Any]:
    settings = _call(C.get_user_profile_settings) or {}
    return {key: settings.get(key) for key in ("measurementSystem", "timeZone")}


YearSection = Literal[
    "profile", "activities", "steps", "sleep", "wellness", "fitness_age", "devices"
]
DEFAULT_SECTIONS: tuple[YearSection, ...] = (
    "profile",
    "activities",
    "steps",
    "sleep",
    "wellness",
    "fitness_age",
)


@mcp.tool(annotations=READ_ONLY)
def get_year_in_review(
    year: int,
    end_date: date | None = None,
    include_devices: bool = False,
    sections: list[YearSection] | None = None,
) -> dict[str, Any]:
    """Return a compact summary of a whole year, for a Garmin Recap deck.

    Covers activities (totals, sports, months, weekdays, records), steps, sleep,
    resting heart rate, intensity minutes and fitness age. Distances come in km and mi,
    elevations in m and ft. end_date defaults to today for the current year, else
    December 31. Sections that Garmin could not return are listed in "unavailable".
    Body weight and composition are not included.

    A full year takes many Garmin requests, spaced out to respect Garmin's rate limit,
    so it can take a minute or more. To fetch it in stages, pass `sections`: any of
    profile, activities, steps, sleep, wellness, fitness_age and devices (default:
    all but devices).

    activities.sources counts activities by manufacturer (e.g. GARMIN, ZWIFT). Garmin's
    API brand guidelines require a "Garmin [device model]" attribution on anything
    built from this data, and data from other sources must not be presented as
    Garmin's. The devices section (or include_devices) gives the activities recorded
    per device (e.g. "Garmin Edge 530") and record_devices, the device behind each
    record. It downloads every activity's original file: about 2 minutes per 100
    activities.
    """
    start = date(year, 1, 1)
    end = end_date or min(date(year, 12, 31), date.today())
    if end < start:
        raise ToolError(f"end_date {end} is before the start of {year}")
    wanted = set(sections or DEFAULT_SECTIONS) | ({"devices"} if include_devices else set())

    summary: dict[str, Any] = {"year": year, "start_date": start, "end_date": end}
    unavailable: dict[str, str] = {}
    activities: list[dict[str, Any]] = []

    def load_activities() -> list[dict[str, Any]]:
        if not activities:
            activities.extend(_fetch_activities(start, end))
        return activities

    def device_summary() -> list[dict[str, Any]]:
        found = _devices_for(load_activities())
        records = year_review.summarize_activities(activities, start, end).get("records") or {}
        summary["record_devices"] = {
            name: found.get(card["activity_id"], {}).get("display_name")
            for name, card in records.items()
            if card and card.get("activity_id") in found
        }
        if "records" in (summary.get("activities") or {}):
            for name, card in summary["activities"]["records"].items():
                if card and name in summary["record_devices"]:
                    card["device"] = summary["record_devices"][name]
        return year_review.summarize_devices(activities, found)

    fetchers: dict[str, Callable[[], Any]] = {
        "profile": _profile_units,
        "activities": lambda: year_review.summarize_activities(load_activities(), start, end),
        "steps": lambda: year_review.summarize_steps(_fetch_chunked(C.get_daily_steps, start, end)),
        "sleep": lambda: year_review.summarize_sleep(
            _fetch_chunked(C.get_daily_sleep_summaries, start, end)
        ),
        "wellness": lambda: year_review.summarize_wellness(
            _fetch_chunked(C.get_daily_summaries, start, end)
        ),
        "fitness_age": lambda: year_review.summarize_fitness_age(_call(C.get_fitness_age, end)),
        "devices": device_summary,
    }
    for name in fetchers:  # fixed order: devices last, so records get their device
        if name not in wanted:
            continue
        try:
            summary[name] = fetchers[name]()
        except ToolError as exc:
            unavailable[name] = str(exc)

    summary["unavailable"] = unavailable
    return summary
