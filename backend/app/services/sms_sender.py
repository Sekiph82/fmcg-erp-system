"""SMS sender. send_otp_sms: OTP (dev mode: console log; prod: Twilio). send_text (M56.S04.T002): any transactional text through
Twilio or Africa's Talking via provider_client (simulator: tests/provider_sim/sms_app.py); returns the carrier's id and cost."""
from __future__ import annotations
import logging

from app.core.provider_http import provider_client
from app.core.config import settings

logger = logging.getLogger(__name__)


async def send_otp_sms(to_number: str, otp: str) -> None:
    if settings.OTP_DEV_DELIVERY_MODE:
        logger.info("[DEV OTP SMS] To=%s OTP=%s (dev mode — not sent)", to_number, otp)
        return

    if not settings.SMS_PROVIDER or not settings.SMS_ACCOUNT_SID:
        raise RuntimeError(
            "SMS OTP delivery not configured. Enter the Africa's Talking (or Twilio) credentials under Integrations > Provider keys."
        )

    if settings.SMS_PROVIDER == "twilio":
        await _send_twilio(to_number, otp)
    elif settings.SMS_PROVIDER == "africastalking":
        await send_text(to_number, f"Your {settings.PROJECT_NAME} code: {otp}. Expires in 5 minutes.")
    else:
        raise RuntimeError(f"Unknown SMS provider: {settings.SMS_PROVIDER!r}")


async def _send_twilio(to_number: str, otp: str) -> None:
    import httpx

    url = (
        f"https://api.twilio.com/2010-04-01/Accounts/"
        f"{settings.SMS_ACCOUNT_SID}/Messages.json"
    )
    body = f"Your {settings.PROJECT_NAME} code: {otp}. Expires in 5 minutes."

    async with provider_client(timeout=10) as client:
        resp = await client.post(
            url,
            data={"From": settings.SMS_SENDER_ID, "To": to_number, "Body": body},
            auth=(settings.SMS_ACCOUNT_SID, settings.SMS_AUTH_TOKEN),
        )

    if resp.status_code >= 400:
        raise RuntimeError(f"Twilio SMS delivery failed (HTTP {resp.status_code})")


class SmsError(RuntimeError):
    """A text the carrier did not accept. retry=False when sending it again cannot help (bad number, bad credentials)."""
    def __init__(self, message: str, retry: bool = True):
        super().__init__(message)
        self.retry = retry


def configured() -> bool:
    return settings.SMS_PROVIDER in ("africastalking", "twilio") and bool(settings.SMS_ACCOUNT_SID and settings.SMS_AUTH_TOKEN)


async def send_text(to: str, body: str) -> dict:
    """One SMS. Returns {"provider", "message_id", "cost"}; raises SmsError. Never logs the body."""
    import httpx
    if not configured():
        raise SmsError("SMS is not set up", retry=False)
    try:
        async with provider_client(timeout=10) as client:
            if settings.SMS_PROVIDER == "africastalking":
                sandbox = settings.SMS_ACCOUNT_SID == "sandbox"
                base = settings.SMS_AT_BASE_URL or f"https://api.{'sandbox.' if sandbox else ''}africastalking.com"
                data = {"username": settings.SMS_ACCOUNT_SID, "to": to, "message": body}
                if settings.SMS_SENDER_ID:
                    data["from"] = settings.SMS_SENDER_ID
                resp = await client.post(f"{base.rstrip('/')}/version1/messaging", data=data,
                                         headers={"apiKey": settings.SMS_AUTH_TOKEN, "Accept": "application/json"})
            else:
                resp = await client.post(
                    f"{settings.SMS_TWILIO_BASE_URL.rstrip('/')}/2010-04-01/Accounts/{settings.SMS_ACCOUNT_SID}/Messages.json",
                    data={"From": settings.SMS_SENDER_ID, "To": to, "Body": body}, auth=(settings.SMS_ACCOUNT_SID, settings.SMS_AUTH_TOKEN))
    except (httpx.ReadTimeout, httpx.WriteTimeout) as e:   # M56 gate: the carrier may have taken it; never send the same text twice
        raise SmsError(f"SMS provider timed out: {type(e).__name__}", retry=False) from None
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:   # never left this side: safe to send again
        raise SmsError(f"SMS provider unreachable: {type(e).__name__}") from None
    except httpx.HTTPError as e:                       # M60 INT-R017: the connection broke mid-request; the text may have gone out
        raise SmsError(f"SMS provider connection failed: {type(e).__name__}", retry=False) from None
    if resp.status_code >= 400:                        # a 5xx may have been taken by the carrier: not re-sent (INT-R017)
        raise SmsError(f"SMS provider answered HTTP {resp.status_code}", retry=resp.status_code in (408, 429))
    try:
        js = resp.json()
    except ValueError:
        js = {}
    if settings.SMS_PROVIDER == "africastalking":     # 201 with a per-recipient status: 100/101/102 accepted
        rec = ((js.get("SMSMessageData") or {}).get("Recipients") or [{}])[0]
        if rec.get("statusCode") not in (100, 101, 102):
            code = rec.get("statusCode")
            raise SmsError(f"SMS rejected: {rec.get('status') or 'no recipient'}", retry=code in (500, 501, 502, 409))
        out = {"provider": "africastalking", "message_id": str(rec.get("messageId") or "")[:64] or None, "cost": str(rec.get("cost") or "")[:32] or None}
        await _ledger("AFRICAS_TALKING_SMS", out, "KES")
        return out
    price = js.get("price")                            # Twilio: usually null until the message is priced
    cost = f"{js.get('price_unit') or ''} {abs(float(price)):.4f}".strip() if price not in (None, "") else None
    out = {"provider": "twilio", "message_id": str(js.get("sid") or "")[:64] or None, "cost": cost}
    await _ledger("TWILIO_SMS", out, "USD")
    return out


async def _ledger(connector: str, sent: dict, default_currency: str) -> None:
    """The carrier-reported price of an accepted text goes to the central API cost ledger (Twilio often prices later: no entry then)."""
    from app.services.integration_usage_service import parse_cost, record_cost_detached
    parsed = parse_cost(sent.get("cost"), default_currency)
    if parsed:
        await record_cost_detached(connector, "sms", parsed[0], parsed[1], sent.get("message_id"))
