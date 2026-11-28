"""M52 R-E20: Anthropic / OpenAI / Gemini providers speak the vendors' HTTP shapes through provider_client against the LLM simulator.
Success, 429 with Retry-After, timeout and a malformed answer all end in the /ai endpoints' 503 notice."""
import httpx
import pytest
from fastapi import HTTPException

from app.api.v1.endpoints import ai as ai_ep
from app.core import provider_http
from app.core.config import settings
from app.services import ai_provider as ap
from tests.provider_sim import llm_app

PROVIDERS = [("anthropic", ap.AnthropicProvider), ("openai", ap.OpenAIProvider), ("gemini", ap.GeminiProvider)]


@pytest.fixture
def sim(monkeypatch):
    app = llm_app.make_app()
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    for k, v in llm_app.sim_settings("http://llm.test").items():
        monkeypatch.setattr(settings, k, v)
    monkeypatch.setattr(settings, "AI_HTTP_TIMEOUT_S", 0.3)
    yield app
    provider_http.set_test_transport(None)


async def _mode(app, mode, **kw):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://llm.test") as c:
        await c.post("/_control/mode", json={"mode": mode, **kw})


@pytest.mark.asyncio
@pytest.mark.parametrize("name,cls", PROVIDERS)
async def test_success_parses_text_and_usage(sim, name, cls):
    r = await cls().generate_text("Forecast POVU AllClean 1 L demand", system="You are an ERP analyst")
    assert r.provider == name and r.text.startswith(f"[sim-{name}]") and r.prompt_tokens > 0 and r.completion_tokens > 0


@pytest.mark.asyncio
@pytest.mark.parametrize("name,cls", PROVIDERS)
async def test_429_carries_retry_after(sim, name, cls):
    await _mode(sim, "rate_limit")
    with pytest.raises(ap.ProviderError) as e:
        await cls().generate_text("x")
    assert e.value.status == 429 and e.value.retry_after == 7.0
    sleeps = []

    async def fake_sleep(s):
        sleeps.append(s)

    with pytest.raises(ap.RateLimited):
        await ap.generate_with_retry(cls(), "x", max_attempts=2, sleep=fake_sleep)
    assert sleeps == [7.0]          # honours Retry-After, not the exponential default


@pytest.mark.asyncio
@pytest.mark.parametrize("name,cls", PROVIDERS)
@pytest.mark.parametrize("mode", ["timeout", "malformed", "rate_limit"])
async def test_failures_end_in_the_503_notice(sim, monkeypatch, name, cls, mode):
    await _mode(sim, mode, timeout_s=1.0)
    provider = cls()

    async def chat(db, message, conversation_history=None, user_id=None):
        return await provider.generate_text(message)

    async def no_limit(*a, **k):
        return None

    monkeypatch.setattr(ai_ep.svc, "generate_chat_response", chat)
    monkeypatch.setattr(ai_ep, "check_rate_limit", no_limit)
    with pytest.raises(HTTPException) as e:
        await ai_ep.chat(ai_ep.ChatRequest(message="How is POVU AllClean selling?"), db=None, current_user=type("U", (), {"id": "u1"})())
    assert e.value.status_code == 503 and e.value.detail == ai_ep.AI_UNAVAILABLE_NOTICE
