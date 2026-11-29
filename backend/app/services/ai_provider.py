"""
Provider-agnostic AI abstraction layer.

Supports:
  - Anthropic (Claude)
  - OpenAI (GPT-4o)
  - Mock (deterministic stubs for testing without API keys)

Usage:
    provider = get_ai_provider()
    text = await provider.generate_text(prompt)
    obj  = await provider.generate_structured_output(prompt, schema_hint)
"""
from __future__ import annotations

import json
import re
import time
import logging
from abc import ABC, abstractmethod
from typing import Any, Optional

from app.core.config import settings

log = logging.getLogger(__name__)


# ── Response container ────────────────────────────────────────────────────────

class AIResponse:
    def __init__(
        self,
        text: str,
        provider: str,
        model: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
    ):
        self.text = text
        self.provider = provider
        self.model = model
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.latency_ms = latency_ms

    def parse_json(self) -> Any:
        """Extract JSON from the response text (handles markdown code fences)."""
        text = self.text.strip()
        # Strip markdown code fences
        match = re.search(r"```(?:json)?\s*([\s\S]+?)```", text)
        if match:
            text = match.group(1).strip()
        # Try to find first { or [
        for start_char in ["{", "["]:
            idx = text.find(start_char)
            if idx != -1:
                try:
                    return json.loads(text[idx:])
                except json.JSONDecodeError:
                    pass
        raise ValueError(f"Could not parse JSON from AI response: {text[:300]}")


# ── Base class ────────────────────────────────────────────────────────────────

class BaseAIProvider(ABC):
    @abstractmethod
    async def generate_text(self, prompt: str, system: Optional[str] = None) -> AIResponse:
        """Generate free-form text."""

    async def generate_structured_output(
        self,
        prompt: str,
        system: Optional[str] = None,
        schema_hint: Optional[str] = None,
    ) -> tuple[Any, AIResponse]:
        """Generate and parse structured JSON output.
        Returns (parsed_object, raw_response).
        """
        if schema_hint:
            full_prompt = f"{prompt}\n\nYou MUST respond with valid JSON only. No explanations. No markdown. Just raw JSON.\n\nSchema hint:\n{schema_hint}"
        else:
            full_prompt = f"{prompt}\n\nYou MUST respond with valid JSON only. No explanations. No markdown. Just raw JSON."
        resp = await generate_interactive(self, full_prompt, system=system)
        obj = resp.parse_json()
        return obj, resp


# ── Hosted LLM providers over HTTP (M52 R-E20) ────────────────────────────────
# All three call the vendors' public REST APIs through provider_client (egress guard + test transport), with a base URL
# per vendor in settings so the local simulator (tests/provider_sim/llm_app.py) can stand in. No SDK is needed.

async def _post_json(url: str, headers: dict, body: dict) -> dict:
    """POST and return the JSON body; any non-2xx, timeout or non-JSON answer raises (the /ai endpoints map that to a 503 notice)."""
    from app.core.provider_http import provider_client
    async with provider_client(timeout=float(settings.AI_HTTP_TIMEOUT_S), allow_plain_http=True) as client:
        r = await client.post(url, headers=headers, json=body)
    if r.status_code >= 400:
        raise ProviderError(f"{r.status_code} from {url.split('?')[0]}", status=r.status_code, retry_after=_retry_after_s(_Resp(r)))
    try:
        return r.json()
    except ValueError as e:
        raise ProviderError("malformed provider response (not JSON)") from e


class _Resp:      # adapts an httpx.Response to what _retry_after_s reads
    def __init__(self, response):
        self.response = response


class AnthropicProvider(BaseAIProvider):
    """Messages API: POST {base}/v1/messages, x-api-key + anthropic-version."""
    def __init__(self):
        self._model = settings.ANTHROPIC_MODEL

    async def generate_text(self, prompt: str, system: Optional[str] = None) -> AIResponse:
        t0 = time.monotonic()
        body: dict = {"model": self._model, "max_tokens": settings.AI_MAX_TOKENS, "messages": [{"role": "user", "content": prompt}]}
        if system:
            body["system"] = system
        try:
            d = await _post_json(settings.ANTHROPIC_BASE_URL.rstrip("/") + "/v1/messages",
                                 {"x-api-key": settings.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01"}, body)
            text = "".join(b.get("text", "") for b in d["content"] if b.get("type") == "text")   # thinking blocks are skipped
            u = d.get("usage") or {}
            return AIResponse(text=text, provider="anthropic", model=self._model, prompt_tokens=u.get("input_tokens", 0),
                              completion_tokens=u.get("output_tokens", 0), latency_ms=int((time.monotonic() - t0) * 1000))
        except Exception as e:
            log.error("Anthropic API error: %s", type(e).__name__)
            raise


class OpenAIProvider(BaseAIProvider):
    """Chat Completions: POST {base}/chat/completions (base ends in /v1), Bearer key."""
    def __init__(self):
        self._model = settings.OPENAI_MODEL

    async def generate_text(self, prompt: str, system: Optional[str] = None) -> AIResponse:
        t0 = time.monotonic()
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        body = {"model": self._model, "messages": messages, "max_tokens": settings.AI_MAX_TOKENS, "temperature": settings.AI_TEMPERATURE}
        try:
            d = await _post_json(settings.OPENAI_BASE_URL.rstrip("/") + "/chat/completions",
                                 {"Authorization": f"Bearer {settings.OPENAI_API_KEY}"}, body)
            u = d.get("usage") or {}
            return AIResponse(text=d["choices"][0]["message"].get("content") or "", provider="openai", model=self._model,
                              prompt_tokens=u.get("prompt_tokens", 0), completion_tokens=u.get("completion_tokens", 0),
                              latency_ms=int((time.monotonic() - t0) * 1000))
        except Exception as e:
            log.error("OpenAI API error: %s", type(e).__name__)
            raise


class GeminiProvider(BaseAIProvider):
    """generateContent: POST {base}/v1beta/models/{model}:generateContent, x-goog-api-key."""
    def __init__(self):
        self._model_name = settings.GEMINI_MODEL

    async def generate_text(self, prompt: str, system: Optional[str] = None) -> AIResponse:
        t0 = time.monotonic()
        body: dict = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                      "generationConfig": {"maxOutputTokens": settings.AI_MAX_TOKENS, "temperature": settings.AI_TEMPERATURE}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        try:
            d = await _post_json(f"{settings.GEMINI_BASE_URL.rstrip('/')}/v1beta/models/{self._model_name}:generateContent",
                                 {"x-goog-api-key": settings.GEMINI_API_KEY}, body)
            text = "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
            u = d.get("usageMetadata") or {}
            return AIResponse(text=text, provider="gemini", model=self._model_name, prompt_tokens=u.get("promptTokenCount", 0),
                              completion_tokens=u.get("candidatesTokenCount", 0), latency_ms=int((time.monotonic() - t0) * 1000))
        except Exception as e:
            log.error("Gemini API error: %s", type(e).__name__)
            raise


# ── Mock provider (no API key needed) ────────────────────────────────────────

MOCK_FORMULATION = {
    "formulation": {
        "name": "Standard Liquid Detergent",
        "product_category": "liquid_detergent",
        "version": "standard",
        "description": "General-purpose liquid detergent for household use",
        "ingredients": [
            {"ingredient_name": "Sodium Lauryl Ether Sulfate (SLES 70%)", "inci_name": "Sodium Laureth Sulfate", "cas_number": "68585-34-2", "percentage": 12.0, "function": "Primary anionic surfactant – foaming and cleaning", "supplier_examples": ["BASF", "Stepan", "Evonik"], "approx_cost_per_kg_usd": 1.20},
            {"ingredient_name": "Cocamidopropyl Betaine (CAPB 30%)", "inci_name": "Cocamidopropyl Betaine", "cas_number": "61789-40-0", "percentage": 4.0, "function": "Amphoteric co-surfactant – mildness and foam stabilizer", "supplier_examples": ["Evonik", "Solvay"], "approx_cost_per_kg_usd": 1.80},
            {"ingredient_name": "Sodium Chloride", "inci_name": "Sodium Chloride", "cas_number": "7647-14-5", "percentage": 1.5, "function": "Viscosity builder", "supplier_examples": ["Local salt suppliers"], "approx_cost_per_kg_usd": 0.10},
            {"ingredient_name": "Citric Acid", "inci_name": "Citric Acid", "cas_number": "77-92-9", "percentage": 0.3, "function": "pH adjuster (target pH 6.5–7.5)", "supplier_examples": ["Jungbunzlauer", "Cargill"], "approx_cost_per_kg_usd": 0.90},
            {"ingredient_name": "Methylchloroisothiazolinone / Methylisothiazolinone (CMIT/MIT 1.5%)", "inci_name": "Methylchloroisothiazolinone, Methylisothiazolinone", "cas_number": "55965-84-9", "percentage": 0.05, "function": "Broad-spectrum preservative system", "supplier_examples": ["Dow Chemical", "Thor"], "approx_cost_per_kg_usd": 8.00},
            {"ingredient_name": "Fragrance (Lemon Fresh)", "inci_name": "Parfum", "cas_number": "N/A", "percentage": 0.5, "function": "Sensory – masking and consumer appeal", "supplier_examples": ["IFF", "Givaudan", "Firmenich"], "approx_cost_per_kg_usd": 4.00},
            {"ingredient_name": "FD&C Yellow #5 (Tartrazine) 1% solution", "inci_name": "CI 19140", "cas_number": "1934-21-0", "percentage": 0.1, "function": "Colorant – visual appeal", "supplier_examples": ["Sensient"], "approx_cost_per_kg_usd": 2.00},
            {"ingredient_name": "Purified Water (DI/RO)", "inci_name": "Aqua", "cas_number": "7732-18-5", "percentage": 81.55, "function": "Solvent / carrier", "supplier_examples": ["In-house production"], "approx_cost_per_kg_usd": 0.002},
        ],
        "process_instructions": [
            "1. Fill mixing vessel with 60% of required water at 25–30°C.",
            "2. Under moderate agitation (100–150 rpm), slowly add SLES 70%. Avoid aeration.",
            "3. Add CAPB and mix for 5 minutes until homogeneous.",
            "4. Dissolve sodium chloride in remaining water separately, then add to batch.",
            "5. Add fragrance and colorant. Mix for 3 minutes.",
            "6. Adjust pH to 6.5–7.5 using citric acid solution (pre-dissolved 10% w/v).",
            "7. When pH is stable, add preservative (CMIT/MIT). Mix 5 minutes.",
            "8. Check viscosity (target: 200–400 cP at 25°C). Adjust with NaCl if needed.",
            "9. Final QC: pH, viscosity, appearance, foam test.",
            "10. Fill and seal. Label with batch number and production date."
        ],
        "processing_temperature": "25–30°C (ambient)",
        "mixing_speed": "100–150 rpm (moderate)",
        "estimated_ph": "6.5–7.5",
        "estimated_viscosity_cP": "200–400",
        "cost_breakdown": {
            "raw_materials_per_kg_usd": 0.38,
            "packaging_estimate_per_unit_usd": 0.15,
            "labor_overhead_per_kg_usd": 0.08,
            "total_cogs_per_kg_usd": 0.61
        },
        "performance_profile": {
            "cleaning_efficiency": "Good (7.5/10)",
            "foam_level": "High",
            "rinse_ability": "Good",
            "stability": "12–18 months at 15–30°C",
            "biodegradability": "Moderate (SLES is readily biodegradable)",
            "skin_mildness": "Moderate",
            "antibacterial": "No – for antibacterial claim, add Benzalkonium Chloride 0.1%"
        },
        "alternatives": {
            "low_cost": {
                "name": "Economy Liquid Detergent",
                "key_changes": "Reduce CAPB to 2%, increase SLES to 14%, remove fragrance → estimated cost $0.28/kg",
                "trade_offs": "Lower foam stability, less skin-mild, no fragrance"
            },
            "premium": {
                "name": "Premium Concentrated Detergent",
                "key_changes": "Add 2% Sodium Lauroyl Sarcosinate, 1% glycerin, use ISO-certified fragrance → estimated cost $0.95/kg",
                "trade_offs": "Better skin feel, enhanced cleaning, higher margin potential"
            },
            "eco": {
                "name": "Bio-Based Eco Detergent",
                "key_changes": "Replace SLES with Coco Glucoside (6%), use COSMOS-approved preservative, add pH-balancing lactic acid → estimated cost $0.72/kg",
                "trade_offs": "Lower foam, shorter shelf life, premium price justified by eco-certification"
            }
        },
        "safety_notes": [
            "SLES may cause mild eye irritation – include eye-wash station in production area.",
            "CMIT/MIT is a sensitizer at high concentrations; keep below 0.0015% active.",
            "Store in HDPE containers; avoid aluminum contact.",
            "Follow local GHS/SDS regulations for labeling."
        ],
        "regulatory_notes": "Compliant with EU Detergents Regulation EC 648/2004. SLES biodegradability ≥90%.",
        "shelf_life": "18–24 months sealed; 6 months after opening"
    }
}

MOCK_PREDICTION = {
    "predictions": [
        {"type": "sales_forecast", "subject": "All Products", "period": "next_30_days", "forecast_value": 2850000, "unit": "KES", "confidence": 0.78, "trend": "up", "trend_pct": 8.5, "risk_level": "low", "summary": "Sales expected to increase 8.5% driven by seasonal demand. Top performer: Liquid Detergent 1L."},
        {"type": "stock_depletion", "subject": "Raw Materials", "period": "next_14_days", "risk_level": "high", "confidence": 0.85, "summary": "3 materials at critical reorder level. SLES 70% will deplete in 8 days at current production rate.", "items_at_risk": ["SLES 70%", "Cocamidopropyl Betaine", "Fragrance FG-0012"]},
        {"type": "demand_prediction", "subject": "Detergent SKUs", "period": "next_30_days", "forecast_value": 45000, "unit": "units", "confidence": 0.72, "trend": "up", "summary": "Demand uptick expected. Recommend increasing production order by 15%."},
        {"type": "cost_trend", "subject": "Raw Material Costs", "period": "next_90_days", "trend": "up", "trend_pct": 4.2, "risk_level": "medium", "confidence": 0.65, "summary": "Petrochemical-derived surfactant costs trending up 4.2% QoQ. Consider forward contracts for SLES."},
        {"type": "supplier_risk", "subject": "Supplier Portfolio", "risk_level": "medium", "confidence": 0.70, "summary": "2 suppliers have single-source risk for critical materials. Recommend qualifying backup suppliers."}
    ],
    "generated_at": "2026-04-10",
    "data_freshness": "Based on last 90 days of ERP data"
}

MOCK_RECOMMENDATION = {
    "recommendations": [
        {"category": "pricing", "title": "Increase Liquid Detergent 1L price by 5%", "reason": "Current gross margin of 32% is below industry benchmark of 38%. Raw material cost increase absorbed; price adjustment justified.", "expected_impact": "Estimated KES 85,000 additional monthly margin", "confidence_level": "high", "priority": "high"},
        {"category": "stock", "title": "Emergency reorder SLES 70% – 500kg", "reason": "Current stock 120kg; 8-day depletion at current rate. Lead time 5 days.", "expected_impact": "Prevent 3-day production stoppage worth KES 180,000", "confidence_level": "high", "priority": "critical"},
        {"category": "supplier", "title": "Qualify alternative supplier for Cocamidopropyl Betaine", "reason": "Single-source dependency on current supplier creates supply risk. 2 alternative suppliers identified.", "expected_impact": "Reduce supply disruption risk by 70%", "confidence_level": "medium", "priority": "medium"},
        {"category": "production", "title": "Schedule additional production run this week", "reason": "Sales forecast +8.5% next month. Current finished goods stock: 12 days. Target: 21 days.", "expected_impact": "Meet forecast demand without stockout", "confidence_level": "high", "priority": "high"},
        {"category": "margin", "title": "Reformulate Economy Line to reduce CAPB from 4% to 2%", "reason": "Economy SKU margin is 18%. Reducing CAPB saves KES 0.08/unit. Quality impact minimal for economy segment.", "expected_impact": "Improve economy line margin from 18% to 24%", "confidence_level": "medium", "priority": "medium"}
    ],
    "generated_at": "2026-04-10"
}

MOCK_SCENARIO = {
    "scenario": {
        "title": "Price increase simulation",
        "type": "price_change",
        "parameters": {"product": "Liquid Detergent 1L", "price_change_pct": 10},
        "expected_impact": {
            "revenue_change_pct": 6.5,
            "volume_change_pct": -3.5,
            "margin_change_pct": 12.8,
            "break_even_months": 1.2
        },
        "risks": [
            "Customer churn risk estimated at 8–12% if competitors don't follow",
            "Distributor resistance likely if margin not shared (recommend 2% distributor incentive)",
            "Potential for private-label switching in price-sensitive segment"
        ],
        "opportunities": [
            "Net revenue increase of KES 120,000/month if elasticity is -0.35 (historical avg)",
            "Signals premium repositioning opportunity",
            "Funds further R&D investment in eco formulation"
        ],
        "recommendation": "Proceed with 7–8% increase (not 10%) to minimize volume impact while capturing margin"
    }
}


class MockProvider(BaseAIProvider):
    """Returns deterministic mock responses. No API key required."""

    async def generate_text(self, prompt: str, system: Optional[str] = None) -> AIResponse:
        prompt_lower = prompt.lower()
        if "formulation" in prompt_lower or "formula" in prompt_lower or "ingredient" in prompt_lower:
            text = json.dumps(MOCK_FORMULATION)
        elif "predict" in prompt_lower or "forecast" in prompt_lower:
            text = json.dumps(MOCK_PREDICTION)
        elif "recommend" in prompt_lower or "suggestion" in prompt_lower:
            text = json.dumps(MOCK_RECOMMENDATION)
        elif "scenario" in prompt_lower or "simulate" in prompt_lower:
            text = json.dumps(MOCK_SCENARIO)
        else:
            # Generic ERP copilot response for free-form chat
            text = (
                "[MOCK/DEV MODE — No API key configured. This is a demo response.]\n\n"
                "I can see the ERP data in context. In production (with a real API key), "
                "I would analyze this data and provide specific, data-grounded answers to your question.\n\n"
                "To enable real AI responses:\n"
                "1. Set ANTHROPIC_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY in your .env file\n"
                "2. Restart the backend\n\n"
                "This mock mode is intentionally non-deceptive — it will not fabricate ERP facts."
            )
        return AIResponse(text=text, provider="mock", model="mock-v1",
                          prompt_tokens=100, completion_tokens=500, latency_ms=50)


# ── Factory ───────────────────────────────────────────────────────────────────

_instance: Optional[BaseAIProvider] = None


def get_ai_provider() -> BaseAIProvider:
    """
    Return the active AI provider.

    Selection logic:
    1. If AI_PROVIDER is explicitly set (not "auto") AND its API key is present → use it.
    2. Otherwise auto-detect: whichever key is present wins.
       Priority: Anthropic → OpenAI → Gemini → Mock.
    """
    global _instance
    if _instance is None:
        provider = settings.AI_PROVIDER.lower()

        # ── Explicit provider requested ───────────────────────────────────────
        if provider == "anthropic":
            if settings.ANTHROPIC_API_KEY:
                _instance = AnthropicProvider()
            else:
                log.warning("AI_PROVIDER=anthropic but ANTHROPIC_API_KEY is not set — auto-detecting")
                provider = "auto"

        if provider == "openai" and _instance is None:
            if settings.OPENAI_API_KEY:
                _instance = OpenAIProvider()
            else:
                log.warning("AI_PROVIDER=openai but OPENAI_API_KEY is not set — auto-detecting")
                provider = "auto"

        if provider == "gemini" and _instance is None:
            if settings.GEMINI_API_KEY:
                _instance = GeminiProvider()
            else:
                log.warning("AI_PROVIDER=gemini but GEMINI_API_KEY is not set — auto-detecting")
                provider = "auto"

        if provider == "mock" and _instance is None:
            _instance = MockProvider()

        # ── Auto-detect: use whichever key is present ─────────────────────────
        if _instance is None:
            if settings.ANTHROPIC_API_KEY:
                log.info("Auto-detected AI provider: Anthropic (Claude)")
                _instance = AnthropicProvider()
            elif settings.OPENAI_API_KEY:
                log.info("Auto-detected AI provider: OpenAI")
                _instance = OpenAIProvider()
            elif settings.GEMINI_API_KEY:
                log.info("Auto-detected AI provider: Google Gemini")
                _instance = GeminiProvider()
            else:
                log.warning("No AI API key found — using mock provider")
                _instance = MockProvider()

    return _instance


# ── M50.S01.T008: rate-limit aware retries and a scripted simulator (additive) ───────────────────────────────────────

class ProviderError(Exception):
    """A model call failed after retries. retry_after is the provider's advice in seconds (None if none was given)."""
    def __init__(self, message: str, status: Optional[int] = None, retry_after: Optional[float] = None, attempts: int = 1):
        super().__init__(message)
        self.status, self.retry_after, self.attempts = status, retry_after, attempts


class RateLimited(ProviderError):
    pass


RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}   # 529 = Anthropic "overloaded"
MAX_RETRY_SLEEP_S = 60.0


def _retry_after_s(exc: Exception) -> Optional[float]:
    """Retry-After header of an SDK/HTTP error: delta-seconds or an HTTP date (RFC 9110 §10.2.3)."""
    headers = getattr(getattr(exc, "response", None), "headers", None) or getattr(exc, "headers", None) or {}
    raw = None
    try:
        raw = headers.get("retry-after") or headers.get("Retry-After")
    except Exception:
        pass
    if raw is None:
        return getattr(exc, "retry_after", None)
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        from email.utils import parsedate_to_datetime
        from datetime import datetime, timezone
        try:
            return max(0.0, (parsedate_to_datetime(str(raw)) - datetime.now(timezone.utc)).total_seconds())
        except Exception:
            return None


async def generate_with_retry(provider: BaseAIProvider, prompt: str, system: Optional[str] = None, *, max_attempts: int = 4,
                              base_delay: float = 1.0, sleep=None, on_attempt=None, before_attempt=None,
                              max_sleep: Optional[float] = None) -> AIResponse:
    """provider.generate_text with retries on 429/5xx/overloaded. Waits Retry-After when the provider sent it, else
    exponential back-off (capped at MAX_RETRY_SLEEP_S). on_attempt(attempt, status, retry_after, response_or_None) is
    called for every attempt (used for measured usage logs); before_attempt() is awaited before every attempt and may
    raise to veto the call (the budget ledger reserves the worst case there). Raises RateLimited / ProviderError when retries run out;
    errors that are not retryable (400, 401, …) are raised at once as ProviderError."""
    import asyncio
    sleep = sleep or asyncio.sleep
    last: Optional[ProviderError] = None
    for attempt in range(1, max_attempts + 1):
        if before_attempt:
            await before_attempt()
        try:
            resp = await provider.generate_text(prompt, system=system)
            if on_attempt:
                await on_attempt(attempt, 200, None, resp)
            return resp
        except Exception as e:
            status = getattr(e, "status_code", None) or getattr(e, "status", None)
            ra = _retry_after_s(e)
            if on_attempt:
                await on_attempt(attempt, status, ra, None)
            if status not in RETRYABLE_STATUS:
                raise ProviderError(f"{type(e).__name__}: {e}"[:300], status, None, attempt) from e
            cls = RateLimited if status == 429 else ProviderError
            last = cls(f"Provider returned {status} ({type(e).__name__})", status, ra, attempt)
            if attempt < max_attempts:
                wait = min(MAX_RETRY_SLEEP_S, ra if ra is not None else base_delay * 2 ** (attempt - 1))
                if max_sleep is not None and wait > max_sleep:   # a waiting user gets the notice now, not after a long sleep
                    break
                await sleep(wait)
    assert last is not None
    raise last


async def generate_interactive(provider: BaseAIProvider, prompt: str, system: Optional[str] = None, *, sleep=None) -> AIResponse:
    """For a person waiting on the screen: one quick second try on a transient provider error (429/5xx/overloaded), never a long
    wait. If the provider asks for more than a few seconds, the error is raised at once and the endpoint answers 503 + Retry-After."""
    return await generate_with_retry(provider, prompt, system, max_attempts=2, base_delay=0.5, max_sleep=3.0, sleep=sleep)


class ScriptedHTTPError(Exception):
    def __init__(self, status: int, retry_after: Optional[float] = None):
        super().__init__(f"scripted HTTP {status}")
        self.status_code = status
        self.response = type("R", (), {"headers": {"retry-after": str(retry_after)} if retry_after is not None else {}})()


class ScriptedProvider(BaseAIProvider):
    """Local simulator for tests and offline evaluation: plays a script of statuses (e.g. [429, 429, 200]) and answers
    deterministically from the prompt (token counts = len/4). Never makes a network call, never costs money."""

    def __init__(self, script: Optional[list] = None, retry_after: Optional[float] = None, reply=None):
        self.script, self.retry_after, self.reply, self.calls = list(script or []), retry_after, reply, 0

    async def generate_text(self, prompt: str, system: Optional[str] = None) -> AIResponse:
        self.calls += 1
        status = self.script.pop(0) if self.script else 200
        if status != 200:
            raise ScriptedHTTPError(status, self.retry_after)
        text = self.reply(prompt) if self.reply else f"[simulated] {prompt[:80]}"
        return AIResponse(text=text, provider="simulator", model="scripted-v1", prompt_tokens=max(1, len(prompt) // 4),
                          completion_tokens=max(1, len(text) // 4), latency_ms=5)


def reset_provider():
    """Force re-instantiation (useful after config changes)."""
    global _instance
    _instance = None
