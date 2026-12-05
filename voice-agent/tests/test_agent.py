"""M56.S06.T001 voice shell, text mode (AgentSession.run(user_input=...)): no LiveKit server, no STT/TTS/LLM provider, no paid call.
The ERP is a scripted fake (httpx.MockTransport) answering like /api/v1/voice-ai; the ERP's own rules are tested in
backend/tests/test_m56_voice_ai_db.py. Here: the agent speaks the ERP's answer word for word, the ERP's hand-off becomes the
transfer_to_human tool call, keypad consent and callback numbers (E.164), and the honest UNSUPPORTED voice."""
import json

import httpx
import pytest
from livekit.agents import AgentSession

from povu_voice.agent import INVALID_NUMBER, PovuVoiceAgent, Unsupported, speech_for
from povu_voice.erp import Erp, Keypad, dtmf_to_e164

SID = "5e55f0c0-0000-4000-8000-000000000001"
ORDER = "Order WEB-POVU1 is confirmed, ordered 2026-12-05, delivery 2026-12-06, payment pending."


class FakeErp:
    def __init__(self):
        self.calls = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content or b"{}")
        self.calls.append((req.url.path, body, req.headers.get("authorization")))
        p = req.url.path
        if p.endswith("/turn"):
            t = body["text"]
            if "refund" in t:
                return httpx.Response(200, json={"text": "I can't do refunds here. I am connecting you to a member of our team now.",
                                                 "action": "transfer"})
            if t in ("1", "yes"):
                return httpx.Response(200, json={"text": "Thank you. How can I help you today?", "action": None})
            return httpx.Response(200, json={"text": ORDER, "action": None})
        if p.endswith("/callback"):
            if not body["phone"].startswith("+"):
                return httpx.Response(422, json={"detail": "The phone number must be in international format"})
            return httpx.Response(200, json={"text": "Thank you. We will call you back on that number.", "action": None})
        return httpx.Response(404, json={"detail": "Not Found"})


@pytest.fixture
def erp():
    fake = FakeErp()
    client = Erp("http://erp.povu-demo.test", "va-test-token", transport=httpx.MockTransport(fake.handler))
    client.fake = fake
    return client


def _llm(erp):
    from povu_voice.erp_llm import ErpLLM
    return ErpLLM(erp, SID)


async def test_order_status_turn_speaks_the_erp_answer_verbatim(erp):
    agent = PovuVoiceAgent(erp, SID)
    async with _llm(erp) as llm, AgentSession(llm=llm) as sess:
        await sess.start(agent)
        result = await sess.run(user_input="Where is my order WEB-POVU1?")
        result.expect.next_event().is_message(role="assistant")
        msg = [e for e in result.events if e.type == "message"][0].item
        assert msg.text_content == ORDER
    path, body, auth = erp.fake.calls[0]
    assert path == f"/api/v1/voice-ai/sessions/{SID}/turn" and body == {"text": "Where is my order WEB-POVU1?"}
    assert auth == "Bearer va-test-token"
    assert not agent.transferred


async def test_refund_is_handed_to_a_person(erp):
    agent = PovuVoiceAgent(erp, SID)
    async with _llm(erp) as llm, AgentSession(llm=llm) as sess:
        await sess.start(agent)
        result = await sess.run(user_input="I want a refund now")
        kinds = [(e.type, getattr(e.item, "name", None)) for e in result.events]   # the spoken line may land before or after the tool
        assert ("function_call", "transfer_to_human") in kinds and any(k == "function_call_output" for k, _ in kinds)
    assert agent.transferred                                          # no TRANSFER_SIP_URI here: ERP queue only


async def test_keypad_consent_and_callback_number(erp):
    agent = PovuVoiceAgent(erp, SID)
    assert await agent.on_key("1") == "Thank you. How can I help you today?"
    assert erp.fake.calls[-1][1] == {"text": "1"}                     # the ERP records the consent
    for k in "071234567":
        assert await agent.on_key(k) is None
    assert await agent.on_key("#") == INVALID_NUMBER                   # 9 digits: not a number, no ERP call
    assert erp.fake.calls[-1][0].endswith("/turn")
    for k in "0712345678#":
        said = await agent.on_key(k)
    assert said.startswith("Thank you. We will call you back") and agent.callback_number == "+254712345678"
    assert erp.fake.calls[-1][1] == {"phone": "+254712345678"}


def test_dtmf_to_e164():
    assert dtmf_to_e164("0712345678") == "+254712345678"
    assert dtmf_to_e164("254712345678") == "+254712345678"
    assert dtmf_to_e164("*0712*345*678") == "+254712345678"
    assert dtmf_to_e164("12345") is None and dtmf_to_e164("") is None and dtmf_to_e164("0" * 16) is None
    k = Keypad()
    assert k.feed("2") == ("consent", "2") and k.feed("1") is None      # consent answered once; later keys collect


def test_unverified_voice_is_unsupported(monkeypatch):
    monkeypatch.setenv("VOICE_TTS_LANGUAGES", "en,tr")
    with pytest.raises(Unsupported, match="UNSUPPORTED"):
        speech_for("sw")
    with pytest.raises(Unsupported):
        speech_for("fr")
