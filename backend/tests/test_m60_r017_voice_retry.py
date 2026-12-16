"""M60 INT-R017: a Twilio POST (place or change a call) is never re-sent when its outcome is unknown. No database, no carrier."""
import httpx
import pytest

from app.core import provider_http
from app.core.config import settings
from app.services import voice_carrier as vc

pytestmark = pytest.mark.asyncio


class _Count(httpx.AsyncBaseTransport):
    def __init__(self, status=None, exc=None):
        self.status, self.exc, self.calls = status, exc, 0

    async def handle_async_request(self, request):
        self.calls += 1
        if self.exc:
            raise self.exc("synthetic", request=request)
        return httpx.Response(self.status, json={"code": 20500, "message": "synthetic"})


@pytest.fixture
def carrier(monkeypatch):
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    monkeypatch.setattr(vc, "_BACKOFF", 0)

    def use(t):
        provider_http.set_test_transport(t)
        return t
    yield use
    provider_http.set_test_transport(None)


URL = "http://twilio.test/2010-04-01/Accounts/AC0/Calls.json"


@pytest.mark.parametrize("status", [500, 503])
async def test_post_after_a_5xx_is_not_sent_again(carrier, status):
    t = carrier(_Count(status=status))
    with pytest.raises(vc.CarrierError) as e:
        await vc._request("POST", URL, {"To": "+254711000004"})
    assert t.calls == 1 and "outcome unknown" in str(e.value)


@pytest.mark.parametrize("exc", [httpx.RemoteProtocolError, httpx.ReadError])
async def test_post_after_a_broken_connection_is_not_sent_again(carrier, exc):
    t = carrier(_Count(exc=exc))
    with pytest.raises(vc.CarrierError):
        await vc._request("POST", URL, {"To": "+254711000004"})
    assert t.calls == 1


async def test_post_that_never_connected_or_was_throttled_is_retried(carrier):
    t = carrier(_Count(exc=httpx.ConnectError))
    with pytest.raises(vc.CarrierError):
        await vc._request("POST", URL, {"To": "+254711000004"})
    assert t.calls == vc.MAX_TRIES
    t = carrier(_Count(status=429))
    with pytest.raises(vc.CarrierError):
        await vc._request("POST", URL, {"To": "+254711000004"})
    assert t.calls == vc.MAX_TRIES


async def test_a_read_is_still_retried_after_a_5xx(carrier):
    t = carrier(_Count(status=503))
    with pytest.raises(vc.CarrierError):
        await vc._request("GET", URL)
    assert t.calls == vc.MAX_TRIES
