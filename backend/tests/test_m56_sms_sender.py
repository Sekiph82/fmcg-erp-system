"""M56.S04.T002 sms_sender.send_text against the local SMS simulator (Twilio + Africa's Talking). No database, never a carrier."""
import httpx
import pytest

from app.core import provider_http
from app.core.config import settings
from app.services import sms_sender
from tests.provider_sim import sms_app

pytestmark = pytest.mark.asyncio


@pytest.fixture
def sim(monkeypatch):
    app = sms_app.create_app()
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    yield app, monkeypatch
    provider_http.set_test_transport(None)


def use(monkeypatch, provider):
    for k, v in sms_app.sim_settings("http://sms.test", provider).items():
        monkeypatch.setattr(settings, k, v)


async def fault(app, *f):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://sms.test") as c:
        await c.post("/_control", json={"faults": list(f)})


async def test_twilio_and_africastalking(sim):
    app, mp = sim
    use(mp, "twilio")
    r = await sms_sender.send_text("+254711000001", "POVU: sorry we missed your call.")
    assert r["provider"] == "twilio" and r["message_id"].startswith("SM") and r["cost"] is None
    use(mp, "africastalking")
    r = await sms_sender.send_text("+254711000001", "POVU: samahani hatukupokea simu yako.")
    assert r == {"provider": "africastalking", "message_id": r["message_id"], "cost": "KES 0.8000"} and r["message_id"].startswith("ATXid_")


async def test_errors_say_whether_a_retry_helps(sim):
    app, mp = sim
    use(mp, "africastalking")
    await fault(app, 406)
    with pytest.raises(sms_sender.SmsError) as e:
        await sms_sender.send_text("+254711000002", "x")
    assert e.value.retry is False and "UserInBlacklist" in str(e.value)
    await fault(app, 503)
    with pytest.raises(sms_sender.SmsError) as e:
        await sms_sender.send_text("+254711000002", "x")
    assert e.value.retry is False          # M60 INT-R017: a 5xx may have been taken by the carrier; never a second text
    use(mp, "twilio")
    await fault(app, 429)
    with pytest.raises(sms_sender.SmsError) as e:
        await sms_sender.send_text("+254711000002", "x")
    assert e.value.retry is True           # throttled: nothing was sent
    await fault(app, "timeout")
    with pytest.raises(sms_sender.SmsError) as e:
        await sms_sender.send_text("+254711000002", "x")
    assert e.value.retry is False and "timed out" in str(e.value)     # M56 gate: it may have been sent; no second text
    with pytest.raises(sms_sender.SmsError) as e:                       # Twilio 21211: bad number, no retry
        await sms_sender.send_text("0711", "x")
    assert e.value.retry is False
    mp.setattr(settings, "SMS_PROVIDER", "")
    with pytest.raises(sms_sender.SmsError) as e:
        await sms_sender.send_text("+254711000002", "x")
    assert e.value.retry is False and "not set up" in str(e.value)


class _Raise(httpx.AsyncBaseTransport):
    def __init__(self, exc):
        self.exc, self.calls = exc, 0

    async def handle_async_request(self, request):
        self.calls += 1
        raise self.exc("synthetic", request=request)


@pytest.mark.parametrize("exc,retry", [(httpx.ConnectError, True), (httpx.ConnectTimeout, True),
                                       (httpx.RemoteProtocolError, False), (httpx.ReadError, False)])
async def test_r017_only_a_request_that_never_left_is_sent_again(sim, exc, retry):
    """M60 INT-R017: no connection -> safe to retry; a connection that broke mid-request -> the text may be out, no retry."""
    app, mp = sim
    use(mp, "africastalking")
    provider_http.set_test_transport(_Raise(exc))
    with pytest.raises(sms_sender.SmsError) as e:
        await sms_sender.send_text("+254711000003", "x")
    assert e.value.retry is retry
