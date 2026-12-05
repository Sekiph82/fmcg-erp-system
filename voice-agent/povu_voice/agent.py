# Uses LiveKit Agents (Apache-2.0): Agent, AgentSession, AgentServer/rtc_session, function_tool; patterns from
# examples/frontdesk, examples/telephony/basic_dtmf_agent.py (agents-main.zip). See ../NOTICE.
"""POVU voice agent worker (M56.S06.T001). A thin voice shell: speech in -> ERP -> speech out.

    ERP_BASE_URL=https://erp.example.com VOICE_AI_TOKEN=... LIVEKIT_URL=... LIVEKIT_API_KEY=... LIVEKIT_API_SECRET=... \
    GOOGLE_APPLICATION_CREDENTIALS=... python -m povu_voice.agent start

* The ERP decides everything (grounded answers, the caller's own data only, refusals, safety escalation, hand-off, consent):
  ErpLLM relays each caller turn to /api/v1/voice-ai and speaks the answer as given.
* Company and language come from the dialled number (the SIP trunk number the call came in on).
* STT per language (Google: en-KE, sw-KE, tr-TR). TTS only for languages listed in VOICE_TTS_LANGUAGES (default en,tr: Swahili
  voice quality is not verified yet); an unsupported language is reported UNSUPPORTED and the caller goes to a person at once.
* Transfer: the ERP has already queued the call; with TRANSFER_SIP_URI set the caller is moved there (SIP REFER), otherwise the
  caller keys a callback number (E.164 checked) and the ERP books a callback.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Optional

from livekit.agents import Agent, AgentSession, JobContext, RunContext, function_tool

from .erp import Erp, Keypad, dtmf_to_e164
from .erp_llm import ErpLLM

log = logging.getLogger("povu-voice-agent")
STT_LANG = {"en": "en-KE", "sw": "sw-KE", "tr": "tr-TR"}
INVALID_NUMBER = "That number is not valid. Please key the full number, for example 0 7 1 2 3 4 5 6 7 8, then the hash key."


class Unsupported(Exception):
    """The language has no verified voice: say so instead of speaking the wrong language."""


def tts_languages() -> set[str]:
    return {x.strip() for x in os.getenv("VOICE_TTS_LANGUAGES", "en,tr").split(",") if x.strip()}


def speech_for(lang: str):
    """(stt, tts) for a queue language; raises Unsupported when the language has no verified TTS voice."""
    if lang not in STT_LANG or lang not in tts_languages():
        raise Unsupported(f"UNSUPPORTED: no verified voice for language {lang!r}")
    from livekit.plugins import google                       # operator venv; not needed by the tests
    return google.STT(languages=[STT_LANG[lang]]), google.TTS(language=STT_LANG[lang])


async def sip_transfer(job: JobContext, uri: str) -> None:
    """SIP REFER of the caller (the SIP participant of the room) to the human queue's number."""
    from livekit import api
    caller = next((p for p in job.room.remote_participants.values() if "sip.callID" in p.attributes), None)
    if caller is not None:
        await job.api.sip.transfer_sip_participant(api.TransferSIPParticipantRequest(
            room_name=job.room.name, participant_identity=caller.identity, transfer_to=uri, play_dialtone=True))


class PovuVoiceAgent(Agent):
    def __init__(self, erp: Erp, session_id: str, greeting: Optional[str] = None, transfer_uri: Optional[str] = None) -> None:
        super().__init__(instructions="Relay of the POVU ERP service agent; the ERP writes every answer.")
        self.erp, self.session_id, self.greeting, self.transfer_uri = erp, session_id, greeting, transfer_uri
        self.transferred = False
        self.callback_number: Optional[str] = None
        self.keypad = Keypad()

    async def on_enter(self) -> None:
        if self.greeting:                                    # includes the recording-consent question (ERP wording)
            self.session.say(self.greeting, allow_interruptions=False)

    @function_tool
    async def transfer_to_human(self, context: RunContext) -> None:
        """Move the caller to a person. Only the ERP asks for this (it has already put the call in the queue)."""
        self.transferred = True
        if self.transfer_uri:
            from livekit.agents import get_job_context
            await sip_transfer(get_job_context(), self.transfer_uri)

    async def create_callback(self, keyed_digits: str) -> str:
        """Book a callback to the number the caller keyed (DTMF, ended with #); the ERP checks E.164 again."""
        num = dtmf_to_e164(keyed_digits)
        if num is None:
            return INVALID_NUMBER
        r = await self.erp.callback(self.session_id, num)
        self.callback_number = num
        return r["text"]

    async def on_key(self, key: str) -> Optional[str]:
        """One DTMF key; returns what to say, if anything."""
        ev = self.keypad.feed(key)
        if ev is None:
            return None
        if ev[0] == "consent":
            return (await self.erp.turn(self.session_id, ev[1]))["text"]
        return await self.create_callback(ev[1]) if ev[0] == "number" else INVALID_NUMBER

async def entrypoint(ctx: JobContext) -> None:                # registered on the AgentServer in main()
    from livekit.plugins import silero
    await ctx.connect()
    caller = await ctx.wait_for_participant()
    did, number = caller.attributes.get("sip.trunkPhoneNumber", ""), caller.attributes.get("sip.phoneNumber", "")
    erp = Erp()
    st = await erp.start(ctx.room.name, did, number)
    sid = st["session_id"]
    try:
        stt, tts = speech_for(st["language"])
    except Unsupported as e:                                 # honest: no voice in that language, straight to a person
        log.warning("%s (session %s)", e, sid)
        await erp.transfer(sid)
        if os.getenv("TRANSFER_SIP_URI"):
            await sip_transfer(ctx, os.environ["TRANSFER_SIP_URI"])
        return
    session = AgentSession(stt=stt, tts=tts, vad=silero.VAD.load(), llm=ErpLLM(erp, sid))
    agent = PovuVoiceAgent(erp, sid, st["text"], os.getenv("TRANSFER_SIP_URI"))
    session.on("close", lambda _ev: asyncio.ensure_future(erp.end(sid)))

    async def _key(digit: str) -> None:
        say = await agent.on_key(digit)
        if say:
            session.say(say)
    ctx.room.on("sip_dtmf_received", lambda ev: asyncio.ensure_future(_key(ev.digit)))
    await session.start(agent, room=ctx.room)


def main() -> None:
    from livekit.agents import AgentServer, cli
    server = AgentServer()
    server.rtc_session(agent_name=os.getenv("AGENT_NAME", "povu-voice"))(entrypoint)
    cli.run_app(server)


if __name__ == "__main__":
    main()
