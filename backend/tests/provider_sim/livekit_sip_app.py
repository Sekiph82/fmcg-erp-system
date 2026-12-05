"""Local simulator for M56.S06.T002 outbound campaign dials: LiveKit SIP CreateSIPParticipant over Twirp. Synthetic only.

Contract followed (LiveKit server API, livekit-api 1.x `SipService.create_sip_participant`, 2026-12):
- POST /twirp/livekit.SIP/CreateSIPParticipant, JSON body {sip_trunk_id, sip_call_to, room_name, participant_identity,
  participant_attributes, wait_until_answered}; `Authorization: Bearer <JWT HS256>` signed with the API secret, iss = API key,
  claim sip.call = true. 200 -> SIPParticipantInfo {participant_id, participant_identity, room_name, sip_call_id}.
  Twirp errors: {"code": "unauthenticated"|"invalid_argument"|"unavailable", "msg": ...} with 401/400/503.
Fault injection: POST /_control {"faults": [503, "timeout"]} consumed one per dial; GET /_control/calls lists dials.
"""
from __future__ import annotations

import secrets

import httpx
import jwt
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

API_KEY = "APIsimPovuVoice01"
API_SECRET = "sim-livekit-secret-0123456789abcdef0123456789"
TRUNK = "ST_simPovuOutbound"


def sim_settings(base: str) -> dict:
    return {"LIVEKIT_URL": base.rstrip("/"), "LIVEKIT_API_KEY": API_KEY, "LIVEKIT_API_SECRET": API_SECRET,
            "LIVEKIT_SIP_OUTBOUND_TRUNK_ID": TRUNK}


def create_app() -> FastAPI:
    app = FastAPI()
    state: dict = {"faults": [], "calls": []}

    @app.post("/_control")
    async def control(request: Request):
        body = await request.json()
        state["faults"] = list(body.get("faults", []))
        if body.get("reset"):
            state["calls"] = []
        return {"ok": True}

    @app.get("/_control/calls")
    async def calls():
        return state["calls"]

    @app.post("/twirp/livekit.SIP/CreateSIPParticipant")
    async def create(request: Request):
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        try:
            claims = jwt.decode(token, API_SECRET, algorithms=["HS256"])
        except jwt.PyJWTError:
            return JSONResponse({"code": "unauthenticated", "msg": "invalid token"}, 401)
        if claims.get("iss") != API_KEY or not (claims.get("sip") or {}).get("call"):
            return JSONResponse({"code": "permission_denied", "msg": "sip.call grant required"}, 403)
        body = await request.json()
        if state["faults"]:
            f = state["faults"].pop(0)
            if f == "timeout":
                raise httpx.ReadTimeout("simulated timeout")
            return JSONResponse({"code": "unavailable", "msg": "simulated"}, int(f))
        if body.get("sip_trunk_id") != TRUNK or not str(body.get("sip_call_to", "")).startswith("+"):
            return JSONResponse({"code": "invalid_argument", "msg": "trunk or number"}, 400)
        state["calls"].append(body)
        return {"participant_id": "PA_" + secrets.token_hex(6), "participant_identity": body["participant_identity"],
                "room_name": body["room_name"], "sip_call_id": "SCL_" + secrets.token_hex(6)}

    return app
