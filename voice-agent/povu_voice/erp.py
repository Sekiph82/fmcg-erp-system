"""Client of the ERP internal voice API (`/api/v1/voice-ai`, bearer VOICE_AI_TOKEN). The ERP holds every rule; this only relays."""
from __future__ import annotations

import os
import re
from typing import Optional

import httpx

E164 = re.compile(r"\+[1-9]\d{7,14}")


def dtmf_to_e164(keys: str, country: str = "254") -> Optional[str]:
    """Digits keyed on the phone pad -> E.164, or None. 07XXXXXXXX / 01XXXXXXXX (Kenya) become +2547... / +2541...;
    a number keyed with its country code (2547...) gets the plus; '*' and '#' are separators the caller may press."""
    d = re.sub(r"[^0-9]", "", keys or "")
    if re.fullmatch(r"0\d{9}", d):
        d = country + d[1:]
    num = "+" + d
    return num if E164.fullmatch(num) else None


class Keypad:
    """Keys from the phone pad (LiveKit SIP DTMF). While consent is open, a lone 1 or 2 answers the greeting's recording question;
    otherwise keys collect until '#' into a callback number. feed() returns ("consent", "1"|"2"), ("number", "+254..."),
    ("invalid", keys) or None while collecting."""

    def __init__(self) -> None:
        self.consent_open, self.keys = True, ""

    def feed(self, key: str):
        # ponytail: a callback number keyed while consent is still open and starting with 2 (254...) loses its first key; close
        # consent after the first spoken turn if callers hit that.
        if self.consent_open and not self.keys and key in ("1", "2"):
            self.consent_open = False
            return ("consent", key)
        if key != "#":
            self.keys = (self.keys + key)[-20:]
            return None
        keys, self.keys = self.keys, ""
        num = dtmf_to_e164(keys)
        return ("number", num) if num else ("invalid", keys)


class ErpError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"{status}: {detail}")
        self.status = status


class Erp:
    def __init__(self, base_url: Optional[str] = None, token: Optional[str] = None, transport: Optional[httpx.AsyncBaseTransport] = None):
        self._c = httpx.AsyncClient(base_url=(base_url or os.environ["ERP_BASE_URL"]).rstrip("/") + "/api/v1/voice-ai",
                                    headers={"Authorization": f"Bearer {token or os.environ['VOICE_AI_TOKEN']}"},
                                    transport=transport, timeout=15)

    async def _post(self, path: str, body: Optional[dict] = None) -> dict:
        r = await self._c.post(path, json=body or {})
        if r.status_code >= 400:
            raise ErpError(r.status_code, r.json().get("detail", r.text) if r.headers.get("content-type", "").startswith("application/json") else r.text)
        return r.json()

    async def start(self, room: str, did: str, caller: str) -> dict:
        return await self._post("/sessions", {"room": room, "did": did, "caller": caller})

    async def turn(self, sid: str, text: str) -> dict:
        return await self._post(f"/sessions/{sid}/turn", {"text": text})

    async def transfer(self, sid: str) -> dict:
        return await self._post(f"/sessions/{sid}/transfer")

    async def callback(self, sid: str, phone: str) -> dict:
        return await self._post(f"/sessions/{sid}/callback", {"phone": phone})

    async def end(self, sid: str, recording_url: Optional[str] = None) -> dict:
        return await self._post(f"/sessions/{sid}/end", {"recording_url": recording_url})

    async def aclose(self) -> None:
        await self._c.aclose()
