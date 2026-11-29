"""M52 G05: the interactive /ai paths (chat and every structured-output insight) retry once, quickly, on a transient provider error,
and never keep a waiting user through a long provider back-off. Local scripted provider: no network, no cost."""
import pytest

from app.services import ai_provider as aip


@pytest.mark.asyncio
async def test_one_quick_retry_recovers_a_transient_error():
    slept = []

    async def sleep(s):
        slept.append(s)

    p = aip.ScriptedProvider([503, 200])
    resp = await aip.generate_interactive(p, "How many POVU AllClean 1 L cases shipped?", sleep=sleep)
    assert resp.text and p.calls == 2 and slept == [0.5]


@pytest.mark.asyncio
async def test_long_provider_backoff_is_not_waited_out():
    slept = []

    async def sleep(s):
        slept.append(s)

    p = aip.ScriptedProvider([429, 200], retry_after=30)
    with pytest.raises(aip.RateLimited) as e:
        await aip.generate_interactive(p, "x", sleep=sleep)
    assert slept == [] and p.calls == 1 and e.value.retry_after == 30      # the endpoint turns this into 503 + Retry-After


@pytest.mark.asyncio
async def test_two_failures_give_up_and_bad_requests_are_not_retried():
    async def sleep(_):
        return None

    p = aip.ScriptedProvider([500, 502, 200])
    with pytest.raises(aip.ProviderError):
        await aip.generate_interactive(p, "x", sleep=sleep)
    assert p.calls == 2
    p = aip.ScriptedProvider([400, 200])
    with pytest.raises(aip.ProviderError):
        await aip.generate_interactive(p, "x", sleep=sleep)
    assert p.calls == 1


@pytest.mark.asyncio
async def test_structured_output_uses_the_quick_retry(monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr("asyncio.sleep", no_sleep)
    p = aip.ScriptedProvider([529, 200], reply=lambda _prompt: '{"risk": "low"}')
    obj, resp = await p.generate_structured_output("Assess stock-out risk for POVU FreshWash 500 ml")
    assert obj == {"risk": "low"} and p.calls == 2


@pytest.mark.asyncio
async def test_batch_callers_keep_the_long_backoff():
    slept = []

    async def sleep(s):
        slept.append(s)

    p = aip.ScriptedProvider([429, 200], retry_after=30)
    assert (await aip.generate_with_retry(p, "x", sleep=sleep)).text and slept == [30]
