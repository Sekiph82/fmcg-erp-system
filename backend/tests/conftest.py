import pytest


@pytest.fixture(autouse=True)
def _login_limiter_in_memory(monkeypatch):
    """Keep the login limiter on its in-memory store during tests.

    Without REDIS_URL it defaults to localhost:6379; when a local Redis happens to run
    (e.g. the docker-compose dev stack), failure counters persisted there leak between
    tests that only reset the in-memory state.
    """
    from app.core import login_limiter

    monkeypatch.setattr(login_limiter, "_get_redis", lambda: None)
    from app.core import token_blocklist  # M52: never touch a local/dev Redis from tests
    monkeypatch.setattr(token_blocklist, "_get_redis", lambda: None)


@pytest.fixture(autouse=True)
def _shared_rate_limiter_in_process(request, monkeypatch):
    """M52.S01.T002: the shared limiter talks to Redis; unit/DB tests stay on its in-process degraded store so a Redis that
    happens to run locally is never touched. Files that need the real thing set the REDIS_URL env flag M52_REDIS_URL and
    mark their tests @pytest.mark.rl_redis."""
    from app.core import rate_limit

    from app.core import provider_http
    provider_http.allow_custom_transport(True)      # M52.S01.T016: tests may inject an in-process wire (production code may not)
    rate_limit.reset()
    if request.node.get_closest_marker("rl_redis") is None:
        monkeypatch.setattr(rate_limit, "get_redis", lambda: None)
    yield
    provider_http.allow_custom_transport(False)
    rate_limit.reset()


@pytest.fixture(autouse=True)
def _off_by_default_connectors_enabled(request):
    """Gmail, Google Calendar and the cloud warehouse adapters refuse (connector_disabled) until an administrator enables them.
    The simulator tests that exercise those adapters run with them enabled; tests marked @pytest.mark.connector_gate run with the
    real default (disabled) and switch them on and off themselves."""
    from app.core import integration_capabilities as caps
    if request.node.get_closest_marker("connector_gate") is not None:
        yield
        return
    caps.FORCE_ENABLED.update({"GMAIL_SYNC", "CALENDAR_SYNC_GOOGLE", "WAREHOUSE_EXPORT_CLOUD"})
    yield
    caps.FORCE_ENABLED.clear()
