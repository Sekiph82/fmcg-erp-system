"""M52 G11: the prospecting agent's ranking step through the REAL Anthropic, OpenAI and Gemini adapters, over HTTP, against the
local LLM simulator (tests/provider_sim/llm_app.py). Until now this step was only tested with an in-process fake provider.
Checked: the provider's JSON is used, the adjustment is clamped, a rationale that cites evidence that does not exist is dropped,
unknown ids are ignored, and a provider failure leaves the run deterministic with the reason named. No real provider, no cost."""
import json

import httpx
import pytest

from app.core import provider_http
from app.core.config import settings
from app.services import ai_provider as ap
from app.services import m50_prospecting_service as svc
from tests.provider_sim import llm_app

PROVIDERS = [("anthropic", ap.AnthropicProvider), ("openai", ap.OpenAIProvider), ("gemini", ap.GeminiProvider)]
CANDS = [
    {"key": "customer:1", "company_name": "Mama Njeri Duka (synthetic)", "score": 0.62, "unknowns": ["employee_count"],
     "evidence": [{"criterion": "segment", "value": "retail", "citation": "crm:1"}, {"criterion": "city", "value": "Nakuru", "citation": "crm:1"}]},
    {"key": "customer:2", "company_name": "Baraka Wholesalers (synthetic)", "score": 0.55, "unknowns": [],
     "evidence": [{"criterion": "segment", "value": "wholesale", "citation": "crm:2"}]},
    {"key": "customer:3", "company_name": "Pwani Mini Mart (synthetic)", "score": 0.40, "unknowns": ["city"],
     "evidence": [{"criterion": "segment", "value": "retail", "citation": "crm:3"}]},
]
ANSWER = [
    {"id": "customer:1", "adjust": 0.9, "rationale": "Retail outlet in Nakuru [E1][E2]; employee count unknown."},     # 0.9 is clamped
    {"id": "customer:2", "adjust": -0.05, "rationale": "Wholesale only [E1]."},
    {"id": "customer:3", "adjust": 0.1, "rationale": "Strong fit [E4]."},                                              # E4 does not exist
    {"id": "customer:99", "adjust": 0.1, "rationale": "Invented prospect [E1]."},                                      # not a candidate
]


@pytest.fixture
def sim(monkeypatch):
    app = llm_app.make_app()
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    for k, v in llm_app.sim_settings("http://llm.test").items():
        monkeypatch.setattr(settings, k, v)
    monkeypatch.setattr(settings, "AI_HTTP_TIMEOUT_S", 0.3)
    yield app
    provider_http.set_test_transport(None)


async def _ctl(app, path, body):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://llm.test") as c:
        return (await c.post(path, json=body)).json()


async def _calls(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://llm.test") as c:
        return (await c.get("/_control/calls")).json()


@pytest.mark.asyncio
@pytest.mark.parametrize("name,cls", PROVIDERS)
async def test_ranking_uses_the_providers_answer_and_keeps_the_guards(sim, monkeypatch, name, cls):
    monkeypatch.setattr(ap, "_instance", cls())
    await _ctl(sim, "/_control/reply", {"text": json.dumps(ANSWER)})
    mode, model, out, error = await svc._llm_rank(CANDS, "POVU home and personal care")
    assert (mode, error) == ("LLM", None) and model
    assert out["customer:1"] == {"adjust": svc.MAX_ADJUST, "rationale": ANSWER[0]["rationale"]}      # clamped to the allowed range
    assert out["customer:2"]["adjust"] == -0.05 and "[E1]" in out["customer:2"]["rationale"]
    assert out["customer:3"] == {"adjust": 0.1, "rationale": None}                                  # cites evidence that is not there
    assert "customer:99" not in out                                                                  # never adds a prospect
    assert len(await _calls(sim)) == 1                                                               # one HTTP call reached the provider API


@pytest.mark.asyncio
@pytest.mark.parametrize("name,cls", PROVIDERS)
@pytest.mark.parametrize("mode", ["rate_limit", "server_error", "malformed", "timeout"])
async def test_provider_failure_keeps_the_run_deterministic_and_says_why(sim, monkeypatch, name, cls, mode):
    monkeypatch.setattr(ap, "_instance", cls())
    await _ctl(sim, "/_control/mode", {"mode": mode, "timeout_s": 1.0})
    got_mode, model, out, error = await svc._llm_rank(CANDS, "POVU home and personal care")
    assert (got_mode, model, out) == ("DETERMINISTIC", None, {}) and error and error.startswith("LLM unavailable")


@pytest.mark.asyncio
@pytest.mark.parametrize("name,cls", PROVIDERS)
async def test_an_answer_that_is_not_the_asked_json_changes_nothing(sim, monkeypatch, name, cls):
    monkeypatch.setattr(ap, "_instance", cls())
    await _ctl(sim, "/_control/reply", {"text": "I think customer 1 is the best prospect."})
    got_mode, _, out, error = await svc._llm_rank(CANDS, "POVU home and personal care")
    assert out == {} and (got_mode == "DETERMINISTIC" and error or got_mode == "LLM")               # never a made-up adjustment
