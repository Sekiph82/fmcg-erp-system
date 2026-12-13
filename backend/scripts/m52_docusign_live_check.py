#!/usr/bin/env python
"""TEST ONLY: send one synthetic POVU quotation through a real DocuSign *developer (demo)* account and read it back.

Runs the ERP's own e-sign service (JWT grant, envelope create, reconcile, signed PDF + certificate download) against
account-d.docusign.com. Refuses any database whose name does not start with m52_, and any auth host that is not the
DocuSign demo host. The private key is read from a file and never printed. The previous DOCUSIGN provider row
(simulator settings used by the walk) is saved before and put back by `restore`. All work runs as --company-id (the
provider settings and quotations are per company under row-level security).

Run with PROVIDER_EGRESS=live ESIGN_LIVE_ENABLED=true for this process only (the shared walk backend stays local):
  python backend/scripts/m52_docusign_live_check.py send --key-file K --integration-key IK --user-id UID --account-id AID \
         --signer-email E --signer-name N --backup B
  python backend/scripts/m52_docusign_live_check.py reconcile --env-id ID --out-dir DIR
  python backend/scripts/m52_docusign_live_check.py restore --backup B
"""
import argparse
import asyncio
import json
import os
import secrets
import sys
import uuid

DEMO_AUTH = "https://account-d.docusign.com"


def _guard():
    from app.core.config import settings
    db = settings.DATABASE_URL.rsplit("/", 1)[-1].split("?")[0]
    if not db.startswith("m52_"):
        sys.exit("refusing: not a disposable m52_* database")


async def _owner(db):
    """m52_owner loaded the way the request dependency loads a user (roles, permissions, scopes)."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    from app.models.role import Role
    from app.models.user import User
    return (await db.execute(select(User).where(User.username == "m52_owner")
                             .options(selectinload(User.roles).selectinload(Role.permissions))
                             .options(selectinload(User.roles).selectinload(Role.access_scopes))
                             .options(selectinload(User.access_scopes)))).scalar_one()


async def send(a):
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.m48_esign import ESignEnvelope, ESignProviderConfig
    from app.models.quotation import Quotation, QuoteStatus
    from app.services import esign_provider_service as svc

    async with AsyncSessionLocal() as db:
        row = await db.get(ESignProviderConfig, "DOCUSIGN")
        if not os.path.exists(a.backup):   # the company's row as it was (or that there was none), for `restore`
            with open(a.backup, "w", encoding="utf-8") as f:
                json.dump({"existed": row is not None} | ({"settings": row.settings, "secrets_sealed": row.secrets_sealed,
                                                           "live_enabled": row.live_enabled} if row else {}), f)
        user = await _owner(db)
        key = open(a.key_file, encoding="utf-8").read()
        ready = await svc.save_config(db, "DOCUSIGN", {"integration_key": a.integration_key, "user_id": a.user_id,
                                                       "auth_base": DEMO_AUTH, "account_id": a.account_id},
                                      {"private_key_pem": key, "connect_hmac_key": secrets.token_hex(32)}, True, user)
        await db.commit()
        print("readiness:", json.dumps({k: ready[k] for k in ("mode", "ready", "reasons")}))
        if not ready["ready"] or ready["mode"] != "LIVE":
            sys.exit("not ready for a live send")
        busy = select(ESignEnvelope.source_id).where(ESignEnvelope.status.in_(svc.OPEN))
        q = (await db.execute(select(Quotation).where(Quotation.quote_no.like("M52-Q-ES-%"), Quotation.status == QuoteStatus.SENT,
                                                      Quotation.id.not_in(busy)).order_by(Quotation.created_at.desc()).limit(1))
             ).scalar_one()
        env = await svc.send(db, provider="DOCUSIGN", source_type="QUOTATION", source_id=q.id, signer_name=a.signer_name,
                             signer_email=a.signer_email, expire_days=7, idempotency_key=f"m52-live-{uuid.uuid4().hex}", user=user)
        print(json.dumps({"env_id": str(env.id), "quote": q.quote_no, "mode": env.mode, "status": env.status,
                          "provider_ref": env.provider_ref, "last": (env.timeline or [{}])[-1]}, default=str))


async def reconcile(a):
    from app.db.session import AsyncSessionLocal
    from app.services import esign_provider_service as svc

    async with AsyncSessionLocal() as db:
        user = await _owner(db)
        env = await svc.reconcile(db, uuid.UUID(a.env_id), "user", user)
        await db.commit()
        out = {"env_id": a.env_id, "mode": env.mode, "status": env.status, "provider_status": env.provider_status,
               "provider_ref": env.provider_ref, "provider_certified": env.provider_certified, "erp_applied": env.erp_applied,
               "error": env.error, "signed_sha256": env.signed_sha256, "evidence_sha256": env.evidence_sha256,
               "timeline": env.timeline}
        if a.out_dir and env.signed_pdf:
            os.makedirs(a.out_dir, exist_ok=True)
            open(os.path.join(a.out_dir, "signed.pdf"), "wb").write(env.signed_pdf)
            open(os.path.join(a.out_dir, "certificate.pdf"), "wb").write(env.evidence_pdf)
        print(json.dumps(out, default=str, indent=1))


async def restore(a):
    from app.db.session import AsyncSessionLocal
    from app.models.m48_esign import ESignProviderConfig
    from app.services import esign_provider_service as svc

    old = json.load(open(a.backup, encoding="utf-8"))
    async with AsyncSessionLocal() as db:
        row = await db.get(ESignProviderConfig, "DOCUSIGN")
        if not old["existed"]:
            await db.delete(row)
        else:
            row.settings, row.secrets_sealed, row.live_enabled = old["settings"], old["secrets_sealed"], old["live_enabled"]
        svc._TOKENS.pop("DOCUSIGN", None)
        await db.commit()
    print("restored the previous DOCUSIGN provider settings")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send")
    for n in ("--key-file", "--integration-key", "--user-id", "--account-id", "--signer-email", "--signer-name", "--backup"):
        s.add_argument(n, required=True)
    r = sub.add_parser("reconcile")
    r.add_argument("--env-id", required=True)
    r.add_argument("--out-dir")
    b = sub.add_parser("restore")
    b.add_argument("--backup", required=True)
    for p in (s, r, b):
        p.add_argument("--company-id", required=True, help="the company the M52 e-sign fixture quotes belong to (row-level security)")
    a = ap.parse_args()
    _guard()
    from app.core.tenant_context import company_context
    with company_context(uuid.UUID(a.company_id)):
        asyncio.run({"send": send, "reconcile": reconcile, "restore": restore}[a.cmd](a))


if __name__ == "__main__":
    main()
