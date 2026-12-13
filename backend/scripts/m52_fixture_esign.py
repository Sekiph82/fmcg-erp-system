#!/usr/bin/env python
"""TEST ONLY (M52 walkthrough): a working simulated DocuSign for the e-signature flows of the persona matrix.

    python backend/scripts/m52_fixture_esign.py setup <marker>   starts the local e-signature simulator when it is not running
                                                                  (127.0.0.1:9450, tests/provider_sim/esign_app.py), registers a throwaway RSA
                                                                  public key with it, saves the DocuSign configuration of the persona company
                                                                  (simulated mode, the matching private key, sealed like the UI does) and makes one
                                                                  SENT quotation with a line; prints the quotation id. The flow then sends it for
                                                                  signature through the real API.
    python backend/scripts/m52_fixture_esign.py tick [Q-no]      the simulator advances the open envelopes (only the one of quote Q-no if given) to completed; prints a
                                                                  fixed id (the flow runner keeps a fixture's printed id)

The simulator holds the envelopes in memory and starts with a long delay, so an envelope stays "sent" until `tick`. Disposable DATABASE_URL
only; synthetic POVU data. Needs the backend environment (DATABASE_URL, secrets) like the other scripts in this folder.
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from urllib.parse import quote
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if os.environ.get("DATABASE_URL", "").startswith("postgresql://"):   # the flow runner exports the plain form for asyncpg scripts
    os.environ["DATABASE_URL"] = os.environ["DATABASE_URL"].replace("postgresql://", "postgresql+asyncpg://", 1)

SIM_PORT = int(os.environ.get("M52_ESIGN_SIM_PORT", "9450"))
SIM = f"http://127.0.0.1:{SIM_PORT}"
KEY_FILE = Path(tempfile.gettempdir()) / "m52_esign_sim_key.pem"
NIL = "00000000-0000-4000-8000-000000000000"


def call(path: str, body: dict | None = None, method: str | None = None, timeout: float = 5.0):
    req = urllib.request.Request(SIM + path, data=json.dumps(body).encode() if body is not None else None, method=method or ("POST" if body is not None else "GET"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def sim_up() -> bool:
    try:
        call("/_control/state", timeout=1.5)
        return True
    except Exception:
        return False


def ensure_sim() -> None:
    if sim_up():
        return
    backend = Path(__file__).resolve().parents[1]
    code = f"import uvicorn; from tests.provider_sim.esign_app import create_esign_app; uvicorn.run(create_esign_app(), host='127.0.0.1', port={SIM_PORT}, log_level='warning')"
    # CREATE_NO_WINDOW, not DETACHED_PROCESS: a venv python.exe re-launches the base interpreter, which would open a visible console
    flags = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0
    subprocess.Popen([sys.executable, "-c", code], cwd=str(backend), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True, start_new_session=os.name != "nt")
    for _ in range(60):
        if sim_up():
            return
        time.sleep(0.5)
    raise RuntimeError("the e-signature simulator did not start")


def keys() -> tuple[str, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    if KEY_FILE.exists():
        k = serialization.load_pem_private_key(KEY_FILE.read_bytes(), password=None)
    else:
        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        KEY_FILE.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    pub = k.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return priv, pub


async def setup(marker: str) -> str:
    from sqlalchemy import select, text

    from app.db.session import AsyncSessionLocal
    from app.models.company import UserCompanyAccess
    from app.models.quotation import Quotation, QuotationLine, QuoteStatus
    from app.models.sales import Customer
    from app.models.user import User
    from app.services import esign_provider_service as esp
    from tests.provider_sim.esign_app import sim_esign_settings

    ensure_sim()
    priv, pub = keys()
    call("/_control", {"ds_public_key": pub, "delay": 3600, "outcome": "complete", "consent": True})
    async with AsyncSessionLocal() as db:
        owner = (await db.execute(select(User).where(User.username == "m52_owner"))).scalars().one()
        company = (await db.execute(select(UserCompanyAccess.company_id).where(UserCompanyAccess.user_id == owner.id))).scalars().first()
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company)})
        await db.execute(text("update esign_provider_configs set secrets_sealed = null where provider = 'DOCUSIGN'"))   # a row sealed by an earlier seed run may use other keys
        await esp.save_config(db, "DOCUSIGN", sim_esign_settings(SIM)["DOCUSIGN"], {"private_key_pem": priv, "connect_hmac_key": "sim-connect-hmac-key"}, False, owner)
        customer = (await db.execute(select(Customer).where(Customer.company_id == company).order_by(Customer.created_at).limit(1))).scalars().first()
        today = date.today()
        q = Quotation(quote_no=f"M52-Q-ES-{marker}"[:50], customer_id=customer.id, company_id=company, quote_date=today, valid_until=today + timedelta(days=30),
                      status=QuoteStatus.SENT, total_amount=Decimal("1680"), tax_amount=Decimal("0"), grand_total=Decimal("1680"))
        db.add(q)
        await db.flush()
        db.add(QuotationLine(quote_id=q.id, line_no=1, description="POVU lemon dish soap 750 ml", qty=Decimal("6"), unit_price=Decimal("280"), line_total=Decimal("1680")))
        await db.commit()
        return str(q.id)


def main() -> int:
    if "m52_walk" not in os.environ.get("DATABASE_URL", ""):
        sys.exit("refusing: DATABASE_URL is not the disposable m52_walk database")
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "setup":
        for attempt in range(4):   # the sim or the database can be busy while other walk runs share the stack
            try:
                print(asyncio.run(setup(sys.argv[2] if len(sys.argv) > 2 else str(int(time.time())))))
                return 0
            except Exception as e:
                print(f"setup attempt {attempt + 1} failed: {type(e).__name__}: {str(e)[:300]}", file=sys.stderr)
                if attempt == 3:
                    raise
                time.sleep(3)
    if mode == "tick":
        ensure_sim()
        only = sys.argv[2] if len(sys.argv) > 2 else ""   # a quote number: only that envelope advances
        call("/_control/tick?force=true" + (f"&only={quote(only)}" if only else ""), {})
        print(NIL)
        return 0
    print("usage: m52_fixture_esign.py setup <marker> | tick [quote-number]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
