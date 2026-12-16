"""Bank API adapters (M60 INT-078 / G-11): read balances and transactions, and check payment status, through a bank's REST API.

The owner has not chosen the bank yet (Equity Jenga / KCB Buni / Co-op / NCBA / other). `BankAdapter` is the interface every
bank implements; `GenericOAuth2RestAdapter` is the reference shape for a bank with an OAuth2 client-credentials REST API and
is driven entirely by config, so a bank whose API looks like that goes live with config only. A bank with a different
auth scheme (mutual TLS, signed requests) gets its own subclass.

Config: settings.BANK_API_CONFIGS_JSON = {"<connection.credentials_ref>": {...}} with
  base_url, token_url, client_id_env, client_secret_env, scope?,
  balance_path "/accounts/{account}/balance", balance_field "data.availableBalance",
  transactions_path "/accounts/{account}/transactions", date_params ["from","to"], transactions_field "data.items",
  txn_fields {reference, date, description, amount, direction?, balance}, credit_values ["C","CREDIT"],
  payment_status_path "/payments/{ref}", payment_status_field "data.status".
Client id/secret: typed in the ERP under Provider keys > Bank API connections ("client_id", "client_secret" inside the entry; the
whole entry is stored encrypted and never shown again), or read from the environment variables named in "client_id_env" /
"client_secret_env" as the fallback. Never stored as plain text."""
from __future__ import annotations

import abc
import json
import os
import time
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from app.core.provider_http import provider_client


class BankAdapterError(RuntimeError):
    pass


@dataclass
class BankTxn:
    reference: str
    txn_date: date
    description: str
    amount: Decimal              # always positive
    is_credit: bool
    balance_after: Optional[Decimal] = None


@dataclass
class PaymentStatus:
    reference: str
    status: str                  # raw bank status
    normalized: str              # PENDING | SUCCESS | FAILED | UNKNOWN


class BankAdapter(abc.ABC):
    @abc.abstractmethod
    async def get_balance(self, account: str) -> Decimal: ...

    @abc.abstractmethod
    async def get_transactions(self, account: str, start: date, end: date) -> List[BankTxn]: ...

    @abc.abstractmethod
    async def get_payment_status(self, payment_ref: str) -> PaymentStatus: ...


def dig(data: Any, path: str) -> Any:
    for part in path.split("."):
        if isinstance(data, list):
            data = data[int(part)]
        elif isinstance(data, dict) and part in data:
            data = data[part]
        else:
            raise BankAdapterError(f"field {path!r} missing in bank response")
    return data


_STATUS = {"SUCCESS": "SUCCESS", "SUCCESSFUL": "SUCCESS", "COMPLETED": "SUCCESS", "PAID": "SUCCESS", "PROCESSED": "SUCCESS",
           "PENDING": "PENDING", "PROCESSING": "PENDING", "INITIATED": "PENDING", "ACCEPTED": "PENDING",
           "FAILED": "FAILED", "REJECTED": "FAILED", "DECLINED": "FAILED", "CANCELLED": "FAILED", "REVERSED": "FAILED"}


class GenericOAuth2RestAdapter(BankAdapter):
    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.base = cfg["base_url"].rstrip("/")
        self._token: Optional[str] = None
        self._expires = 0.0

    async def _bearer(self) -> str:
        if self._token and time.time() < self._expires - 30:
            return self._token
        # typed in the ERP (stored encrypted with the rest of the entry) first, the named environment variable as fallback
        cid = self.cfg.get("client_id") or os.environ.get(self.cfg.get("client_id_env", ""), "")
        secret = self.cfg.get("client_secret") or os.environ.get(self.cfg.get("client_secret_env", ""), "")
        if not cid or not secret:
            raise BankAdapterError("bank client id/secret are not set (enter them in Provider keys or set the environment variables)")
        form = {"grant_type": "client_credentials", **({"scope": self.cfg["scope"]} if self.cfg.get("scope") else {})}
        async with provider_client(timeout=20.0) as client:
            r = await client.post(self.cfg["token_url"], data=form, auth=(cid, secret))
        if r.status_code != 200 or "access_token" not in r.json():
            raise BankAdapterError(f"bank token request refused (HTTP {r.status_code})")
        body = r.json()
        self._token, self._expires = body["access_token"], time.time() + float(body.get("expires_in", 300))
        return self._token

    async def _get(self, path: str, params: Optional[dict] = None) -> Any:
        for attempt in (1, 2):
            token = await self._bearer()
            async with provider_client(timeout=30.0) as client:
                r = await client.get(self.base + path, params=params, headers={"Authorization": f"Bearer {token}"})
            if r.status_code == 401 and attempt == 1:
                self._token = None            # expired early: fetch a new token once
                continue
            if r.status_code >= 400:
                raise BankAdapterError(f"bank API HTTP {r.status_code}")
            return r.json()

    async def get_balance(self, account: str) -> Decimal:
        data = await self._get(self.cfg.get("balance_path", "/accounts/{account}/balance").format(account=account))
        return Decimal(str(dig(data, self.cfg.get("balance_field", "balance"))))

    async def get_transactions(self, account: str, start: date, end: date) -> List[BankTxn]:
        f_name, t_name = self.cfg.get("date_params", ["from", "to"])
        data = await self._get(self.cfg.get("transactions_path", "/accounts/{account}/transactions").format(account=account),
                               {f_name: start.isoformat(), t_name: end.isoformat()})
        rows = dig(data, self.cfg["transactions_field"]) if self.cfg.get("transactions_field") else data
        m = {"reference": "reference", "date": "date", "description": "description", "amount": "amount", **(self.cfg.get("txn_fields") or {})}
        credits = {str(v).upper() for v in self.cfg.get("credit_values", ["C", "CR", "CREDIT"])}
        out = []
        for row in rows:
            amount = Decimal(str(dig(row, m["amount"])))
            if m.get("direction"):
                is_credit = str(dig(row, m["direction"])).upper() in credits
            else:
                is_credit = amount >= 0
            bal = dig(row, m["balance"]) if m.get("balance") and m["balance"].split(".")[0] in row else None
            out.append(BankTxn(reference=str(dig(row, m["reference"])), txn_date=datetime.fromisoformat(str(dig(row, m["date"]))[:19]).date(),
                               description=str(dig(row, m["description"]))[:1000], amount=abs(amount), is_credit=is_credit,
                               balance_after=Decimal(str(bal)) if bal is not None else None))
        return out

    async def get_payment_status(self, payment_ref: str) -> PaymentStatus:
        data = await self._get(self.cfg["payment_status_path"].format(ref=payment_ref))
        raw = str(dig(data, self.cfg.get("payment_status_field", "status")))
        return PaymentStatus(payment_ref, raw, _STATUS.get(raw.upper(), "UNKNOWN"))


def load_adapter(credentials_ref: Optional[str], settings: Any) -> BankAdapter:
    """The adapter for a connection's credentials_ref; BankAdapterError when the bank is not configured."""
    raw = getattr(settings, "BANK_API_CONFIGS_JSON", "") or ""
    try:
        cfgs = json.loads(raw) if raw else {}
    except ValueError as exc:
        raise BankAdapterError("BANK_API_CONFIGS_JSON is not valid JSON") from exc
    cfg = cfgs.get(credentials_ref or "")
    if not cfg:
        raise BankAdapterError(f"no bank API configuration for credentials_ref {credentials_ref!r}")
    for key in ("base_url", "token_url"):
        if not cfg.get(key):
            raise BankAdapterError(f"bank API configuration is missing {key}")
    if not all(cfg.get(what) or cfg.get(what + "_env") for what in ("client_id", "client_secret")):
        raise BankAdapterError("bank API configuration is missing the client id or client secret")
    return GenericOAuth2RestAdapter(cfg)
