"""M52 G09: the AI budget ledger is settled from the usage each provider REPORTS, per provider. The real Anthropic, OpenAI and
Gemini adapters call the local HTTP simulator (tests/provider_sim/llm_app.py), the run meter logs the reported tokens and the
ledger ends with exactly that cost spent and nothing left reserved. DB part needs M52_DB=1. No real provider, no cost."""
import os
import uuid
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from app.core import provider_http
from app.core.config import settings
from app.services import ai_provider as ap
from tests.provider_sim import llm_app

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")
# (adapter, tokens the simulator reports for it: input, output)
PROVIDERS = [("anthropic", ap.AnthropicProvider, 12, 9), ("openai", ap.OpenAIProvider, 11, 8), ("gemini", ap.GeminiProvider, 10, 7)]
RATES = {"rate_input_per_1k": 3.0, "rate_output_per_1k": 15.0}


@pytest.fixture
def sim(monkeypatch):
    provider_http.set_test_transport(httpx.ASGITransport(app=llm_app.make_app()))
    for k, v in llm_app.sim_settings("http://llm.test").items():
        monkeypatch.setattr(settings, k, v)
    yield
    provider_http.set_test_transport(None)


@pytest.mark.asyncio
async def test_ledger_is_settled_from_each_providers_reported_usage(sim):
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal, engine
    from app.services import agent_budget as bud
    from app.services.agent_service import Meter

    try:
        async with AsyncSessionLocal() as s:
            for t in ("ai_budget_counters", "ai_budget_reservations", "ai_usage_log"):
                await s.execute(text(f"DELETE FROM {t}"))
            await s.commit()
        caps, user, expected_total = {"company": 100, "user": 100, "agent": 100}, uuid.uuid4(), Decimal(0)
        for name, cls, ptok, ctok in PROVIDERS:
            agent, job = SimpleNamespace(id=uuid.uuid4()), SimpleNamespace(id=uuid.uuid4())
            res = await bud.reserve(agent_id=agent.id, user_id=user, est_cost=Decimal("1.0"), est_tokens=1000, caps=caps, key=f"g09-{name}")
            assert res.ok
            meter = Meter(job, agent, user, RATES, caps, res)
            resp = await ap.generate_with_retry(cls(), "Forecast POVU AllClean 1 L demand", on_attempt=meter.on_attempt)
            assert (resp.provider, resp.prompt_tokens, resp.completion_tokens) == (name, ptok, ctok)
            assert await bud.settle(res.id)
            cost = (Decimal(ptok) / 1000 * 3 + Decimal(ctok) / 1000 * 15).quantize(Decimal("0.000001"))
            expected_total += cost
            async with AsyncSessionLocal() as s:
                log = (await s.execute(text("SELECT provider, source, prompt_tokens, completion_tokens, cost, outcome FROM ai_usage_log "
                                            "WHERE job_id = :j"), {"j": job.id})).all()
                agent_row = (await s.execute(text("SELECT reserved_cost, spent_cost FROM ai_budget_counters WHERE scope_type = 'AGENT' "
                                                  "AND scope_id = :a"), {"a": str(agent.id)})).one()
            assert [tuple(r) for r in log] == [(name, "PROVIDER", ptok, ctok, cost, "OK")]       # the provider's own numbers, not an estimate
            assert (Decimal(agent_row[0]), Decimal(agent_row[1])) == (Decimal(0), cost)           # hold released, measured cost spent
        async with AsyncSessionLocal() as s:
            company = (await s.execute(text("SELECT reserved_cost, spent_cost FROM ai_budget_counters WHERE scope_type = 'COMPANY'"))).one()
            by_provider = dict((await s.execute(text("SELECT provider, sum(cost) FROM ai_usage_log GROUP BY provider"))).all())
        assert (Decimal(company[0]), Decimal(company[1])) == (Decimal(0), expected_total)         # the three providers add up, nothing lost
        assert set(by_provider) == {"anthropic", "openai", "gemini"} and sum(by_provider.values()) == expected_total
    finally:
        await engine.dispose()
