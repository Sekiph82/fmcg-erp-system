"""M52.S01.T019 AI-3 / AI-5: the AI_SEND_*_NAMES flags mask party names before data reaches the LLM, and a provider
timeout or 429 on the core /ai endpoints is a clear 503 notice, never a 500 with the raw error."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints import ai as ai_ep
from app.core import ai_safety
from app.core.config import settings

CTX = {
    "sales_90d": {"top_customers": [{"name": "Mama Njeri Shop", "kes": 1200}], "customer_name": "Kibo Traders"},
    "procurement": {"suppliers": [{"name": "Rift Packaging Ltd"}], "supplier_name": "Rift Packaging Ltd"},
    "inventory": {"low_stock_items": [{"name": "POVU AllClean 1 L", "qty": 3}]},
}


def test_party_names_are_masked_by_default(monkeypatch):
    monkeypatch.setattr(settings, "AI_MASK_EXTERNAL_CONTEXT", True)
    monkeypatch.setattr(settings, "AI_SEND_CUSTOMER_NAMES_TO_LLM", False)
    monkeypatch.setattr(settings, "AI_SEND_SUPPLIER_NAMES_TO_LLM", False)
    out = str(ai_safety.mask_sensitive_context(CTX))
    for secret in ("Mama Njeri", "Kibo Traders", "Rift Packaging"):
        assert secret not in out
    assert "Customer #1" in out and "Supplier #1" in out and "POVU AllClean 1 L" in out   # products have their own flag


def test_party_name_flags_let_names_through(monkeypatch):
    monkeypatch.setattr(settings, "AI_MASK_EXTERNAL_CONTEXT", True)
    monkeypatch.setattr(settings, "AI_SEND_CUSTOMER_NAMES_TO_LLM", True)
    monkeypatch.setattr(settings, "AI_SEND_SUPPLIER_NAMES_TO_LLM", False)
    out = str(ai_safety.mask_sensitive_context(CTX))
    assert "Mama Njeri Shop" in out and "Kibo Traders" in out and "Rift Packaging" not in out


class _FailingProvider:
    def __init__(self, exc):
        self.exc = exc

    async def generate_text(self, *a, **k):
        raise self.exc


@pytest.mark.asyncio
@pytest.mark.parametrize("exc", [TimeoutError("read timed out"), RuntimeError("429 rate_limit_error sk-secret-key")])
async def test_provider_failure_is_a_503_notice_not_a_500(monkeypatch, exc):
    provider = _FailingProvider(exc)

    async def fake_chat(db, message, conversation_history=None, user_id=None):
        return await provider.generate_text(message)

    async def no_limit(*a, **k):
        return None

    monkeypatch.setattr(ai_ep.svc, "generate_chat_response", fake_chat)
    monkeypatch.setattr(ai_ep, "check_rate_limit", no_limit)
    user = SimpleNamespace(id="u1")
    with pytest.raises(HTTPException) as e:
        await ai_ep.chat(ai_ep.ChatRequest(message="How is POVU AllClean selling?"), db=None, current_user=user)
    assert e.value.status_code == 503 and e.value.detail == ai_ep.AI_UNAVAILABLE_NOTICE
    assert "sk-secret-key" not in str(e.value.detail) and e.value.headers["Retry-After"] == "30"

    async def fake_predict(*a, **k):
        return await provider.generate_text("x")

    monkeypatch.setattr(ai_ep.svc, "generate_predictions", fake_predict)
    with pytest.raises(HTTPException) as e:
        await ai_ep.generate_predictions(ai_ep.PredictionRequest(prediction_types=["demand"]), db=None, current_user=user)
    assert e.value.status_code == 503
