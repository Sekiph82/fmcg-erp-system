# POVU voice agent worker (M56.S06.T001)

A LiveKit Agents worker that answers phone calls (LiveKit SIP) as a thin voice shell over the ERP. It has no model of its own:
each caller turn goes to the ERP (`/api/v1/voice-ai`), whose grounded service agent writes the answer, which is spoken word for word.

- The ERP holds the rules: the caller's own orders and invoices only, refunds/cancellations refused and handed to a person, safety
  words escalated into a lot-linked complaint, recording only after spoken or keyed consent, CallLog with transcript and retention.
- Company and queue language come from the dialled number: set `did` and `ai_agent = true` on the voice queue in the ERP.
- Hand-off: the ERP queues the call; with `TRANSFER_SIP_URI` the caller is moved there (SIP REFER). Keypad: `1`/`2` answer the
  consent question, a number ended with `#` books a callback (E.164 checked here and in the ERP).
- Voices: STT per language (Google en-KE, sw-KE, tr-TR); TTS only for `VOICE_TTS_LANGUAGES` (default `en,tr`). A queue in another
  language is reported UNSUPPORTED and goes straight to a person.

## Own venv (never the backend's)

```
python -m venv .venv && .venv/Scripts/pip install -e .[test]
.venv/Scripts/python -m pytest          # text-mode sessions against a scripted ERP; no server, no provider, no cost
```

## Run (needs real accounts: LiveKit server + SIP service and trunk/DID, Google credentials)

`ERP_BASE_URL`, `VOICE_AI_TOKEN` (same value as the ERP setting), `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`,
`GOOGLE_APPLICATION_CREDENTIALS`, optional `TRANSFER_SIP_URI`, `VOICE_TTS_LANGUAGES`, `AGENT_NAME` (dispatch rule name), then
`python -m povu_voice.agent start`.
