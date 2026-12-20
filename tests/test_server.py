import importlib.metadata
import json
import platform
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from fastmcp.utilities.asgi_transport import run_asgi_lifespan
from fastmcp.utilities.tests import ASGIServer, asgi_server
from garmin_personal_api import GarminPersonalApiClient, GarminPersonalApiError, HttpError

from garmin_mcp import server


@pytest.fixture
def session(monkeypatch):
    fake = SimpleNamespace(client=Mock(spec=GarminPersonalApiClient), refresh=Mock())
    monkeypatch.setattr(server, "_session", lambda: fake)
    return fake


@pytest.fixture
def api(session):
    return session.client


@pytest.fixture
def refresh(session):
    return session.refresh


async def call(name, **arguments):
    async with Client(server.mcp) as client:
        return await client.call_tool(name, arguments)


def _http_error(status_code):
    return HttpError(status_code=status_code, method="GET", url="https://x", response_text="")


async def test_lists_all_tools():
    async with Client(server.mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
    assert len(tools) == 28
    assert all(tool.annotations.read_only_hint for tool in tools.values())
    date_schema = tools["get_daily_steps"].input_schema["properties"]["start_date"]
    assert date_schema["format"] == "date"


async def test_server_info_reports_versions():
    async with Client(server.mcp) as client:
        resources = {str(r.uri): r for r in await client.list_resources()}
        contents = await client.read_resource(server.SERVER_INFO_URI)
    assert resources[server.SERVER_INFO_URI].mime_type == "application/json"
    info = json.loads(contents[0].text)
    assert info["python"] == platform.python_version()
    assert info["packages"] == {
        package: importlib.metadata.version(package) for package in server.REPORTED_PACKAGES
    }


def test_missing_package_reported_as_none():
    assert server._installed_version("no-such-package-for-garmin-mcp") is None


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
        start=0,
        limit=20,
        start_date=None,
        end_date=None,
        activity_type=None,
        activity_sub_type=None,
    )


async def test_search_activities_by_sub_type(api):
    api.search_activities.return_value = []
    await call("search_activities", activity_type="running", activity_sub_type="trail_running")
    filters = api.search_activities.call_args.kwargs
    assert filters["activity_type"] == "running"
    assert filters["activity_sub_type"] == "trail_running"


async def test_activity_types(api):
    types = [{"key": "running", "parent": None}, {"key": "trail_running", "parent": "running"}]
    api.get_activity_types.return_value = types
    result = await call("get_activity_types")
    assert json.loads(result.content[0].text) == types
    api.get_activity_types.assert_called_once_with()


@pytest.mark.parametrize("sports", [None, ["RUNNING", "CYCLING"]])
async def test_daily_vo2_max(api, sports):
    api.get_daily_vo2_max.return_value = []
    arguments = {} if sports is None else {"sports": sports}
    await call("get_daily_vo2_max", start_date="2026-10-01", end_date="2026-10-03", **arguments)
    api.get_daily_vo2_max.assert_called_once_with(
        date(2026, 10, 1), date(2026, 10, 3), sport=sports
    )


async def test_menstrual_day_view_defaults_today(api):
    api.get_menstrual_cycle_day_view.return_value = {}
    await call("get_menstrual_cycle_day_view", calendar_date="2026-10-01")
    api.get_menstrual_cycle_day_view.assert_called_once_with(date(2026, 10, 1), date.today())


async def test_401_refreshes_and_retries_once(api, refresh):
    api.get_activity.side_effect = [_http_error(401), {"activityId": 5}]
    result = await call("get_activity", activity_id=5)
    assert result.data == {"activityId": 5}
    refresh.assert_called_once_with()
    assert api.get_activity.call_count == 2


async def test_non_401_http_error_not_retried(api, refresh):
    api.get_activity.side_effect = _http_error(404)
    with pytest.raises(ToolError, match="HTTP 404"):
        await call("get_activity", activity_id=5)
    refresh.assert_not_called()


def _rate_limited(retry_in=57):
    return HttpError(
        status_code=429,
        method="GET",
        url="https://x",
        response_text=json.dumps({"count": 101, "limit": 100, "retryInSeconds": retry_in}),
    )


@pytest.fixture
def sleeps(monkeypatch):
    waited = []
    monkeypatch.setattr(server, "_sleep", waited.append)
    return waited


async def test_rate_limit_waits_and_retries(api, sleeps):
    api.get_activity.side_effect = [_rate_limited(57), {"activityId": 5}]
    result = await call("get_activity", activity_id=5)
    assert result.data == {"activityId": 5}
    assert sleeps == [57.0]


async def test_rate_limit_wait_is_capped_and_defaulted(api, sleeps):
    unparseable = HttpError(status_code=429, method="GET", url="https://x", response_text="busy")
    api.get_activity.side_effect = [_rate_limited(10_000), unparseable, {"activityId": 5}]
    await call("get_activity", activity_id=5)
    assert sleeps == [server.RATE_LIMIT_MAX_WAIT, server.RATE_LIMIT_DEFAULT_WAIT]


async def test_rate_limit_gives_up(api, sleeps):
    api.get_activity.side_effect = _rate_limited()
    with pytest.raises(ToolError, match="HTTP 429"):
        await call("get_activity", activity_id=5)
    assert len(sleeps) == server.RATE_LIMIT_RETRIES


async def test_missing_key_becomes_tool_error(monkeypatch, tmp_path):
    monkeypatch.setenv(server.KEY_FILE_ENV_VAR, str(tmp_path / "missing"))
    with pytest.raises(ToolError, match="does not exist"):
        await call("get_heart_rate_zones")


async def test_library_error_becomes_tool_error(api):
    api.get_fitness_age.side_effect = GarminPersonalApiError("boom")
    with pytest.raises(ToolError, match="boom"):
        await call("get_fitness_age", calendar_date="2026-10-01")


# Multi-user HTTP


@pytest.fixture
def garmin(monkeypatch, tmp_path):
    """Fake Garmin: keys starting with "good-" are valid, and each gets its own client."""
    monkeypatch.setattr(server, "_sessions", {})
    monkeypatch.setenv(server.TOKEN_DIR_ENV_VAR, str(tmp_path / "tokens"))
    clients = {}
    authenticators = []

    def make_auth(**kwargs):
        auth = Mock()
        auth.cache_file = kwargs.get("bearer_token_cache_file")

        def obtain_token(api_key, force_refresh=False):
            if not api_key.startswith("good-"):
                raise _http_error(401)
            return SimpleNamespace(access_token=f"bearer-for-{api_key}")

        auth.obtain_token.side_effect = obtain_token
        authenticators.append(auth)
        return auth

    def make_client(bearer_token):
        client = Mock(spec=GarminPersonalApiClient)
        client.get_user_profile_settings.return_value = {"bearer": bearer_token}
        clients[bearer_token] = client
        return client

    monkeypatch.setattr(server, "PersonalApiAuthenticator", make_auth)
    monkeypatch.setattr(server, "GarminPersonalApiClient", make_client)
    return SimpleNamespace(clients=clients, authenticators=authenticators)


@pytest.fixture
async def http():
    async with asgi_server(server.mcp) as running:
        yield running


def _bearer(key):
    return {"Authorization": f"Bearer {key}"}


async def test_http_users_get_their_own_data(garmin, http):
    for key in ("good-alice", "good-bob"):
        async with http.client(headers=_bearer(key)) as client:
            result = await client.call_tool("get_user_profile_settings", {})
        assert result.data == {"bearer": f"bearer-for-{key}"}
    assert set(garmin.clients) == {"bearer-for-good-alice", "bearer-for-good-bob"}
    cache_files = {auth.cache_file for auth in garmin.authenticators}
    assert len(cache_files) == 2
    assert all(path.parent == server._token_dir() for path in cache_files)


async def test_http_reuses_session_for_same_key(garmin, http):
    for _ in range(2):
        async with http.client(headers=_bearer("good-alice")) as client:
            await client.call_tool("get_user_profile_settings", {})
    assert len(garmin.authenticators) == 1


async def test_http_rejects_invalid_key(garmin, http):
    with pytest.raises(Exception, match="error response"):
        async with http.client(headers=_bearer("bad-key")) as client:
            await client.list_tools()
    assert garmin.clients == {}


async def test_http_requires_bearer(garmin, http):
    with pytest.raises(Exception, match="error response"):
        async with http.client() as client:
            await client.list_tools()
    assert garmin.authenticators == []


async def test_verifier_accepts_good_and_rejects_bad_keys(garmin):
    verifier = server.GarminKeyVerifier()
    assert (await verifier.verify_token("good-alice")).token == "good-alice"
    assert await verifier.verify_token("bad-key") is None


async def test_idle_sessions_are_evicted(garmin, monkeypatch):
    server._session_for("good-alice", remote=True)
    stale = server._sessions[server._fingerprint("good-alice")]
    stale.last_used -= server.SESSION_IDLE_SECONDS + 1
    server._session_for("good-bob", remote=True)
    assert server._fingerprint("good-alice") not in server._sessions
    stale.auth.close.assert_called_once_with()


async def test_asgi_app_serves_authenticated_users(garmin):
    from garmin_mcp.asgi import app

    async with run_asgi_lifespan(app):
        running = ASGIServer(url="http://127.0.0.1/mcp", app=app, transport_type="http")
        async with running.client(headers=_bearer("good-alice")) as client:
            result = await client.call_tool("get_user_profile_settings", {})
        assert result.data == {"bearer": "bearer-for-good-alice"}
        async with running.http_client() as http_client:
            response = await http_client.post("/mcp", json={})
        assert response.status_code == 401


# Telemetry


@pytest.fixture(scope="module")
def spans():
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    return exporter


async def test_spans_identify_user_without_leaking_key(garmin, http, spans):
    spans.clear()
    async with http.client(headers=_bearer("good-alice")) as client:
        await client.call_tool("get_user_profile_settings", {})
    finished = spans.get_finished_spans()
    tool_spans = [s for s in finished if s.attributes.get("enduser.id")]
    assert tool_spans
    assert {s.attributes["enduser.id"] for s in tool_spans} == {
        server._fingerprint("good-alice")[:16]
    }
    for span in finished:
        assert "good-alice" not in span.name
        assert not any("good-alice" in str(value) for value in span.attributes.values())


def test_pacer_spaces_requests(monkeypatch):
    clock = [100.0]
    waited = []
    monkeypatch.setattr(server, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(server, "_sleep", waited.append)
    pacer = server._Pacer(interval=0.5)
    pacer.wait()  # first request: no wait
    pacer.wait()  # immediately after: waits a full interval
    clock[0] += 5.0
    pacer.wait()  # long after: no wait
    assert waited == [0.5]


def test_call_on_paces_every_attempt(monkeypatch):
    session = SimpleNamespace(
        client=Mock(spec=GarminPersonalApiClient), refresh=Mock(), pacer=Mock()
    )
    session.client.get_activity.side_effect = [_http_error(401), {"activityId": 5}]
    assert server._call_on(session, GarminPersonalApiClient.get_activity, 5) == {"activityId": 5}
    assert session.pacer.wait.call_count == 2


def test_sessions_get_their_own_pacer(garmin):
    alice = server._session_for("good-alice", remote=True)
    bob = server._session_for("good-bob", remote=True)
    assert alice.pacer is not bob.pacer
    assert alice.pacer.interval == server.REQUEST_INTERVAL
