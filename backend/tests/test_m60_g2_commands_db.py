"""M60 G2 command API: INT-013 version check sees unsequenced changes; INT-014/021/YENI-1 atomic idempotency (needs ECO_DB=1)."""
import asyncio
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from tests.m60_g2_support import DB, mock_idp, seed, stock_qty  # noqa: F401  (mock_idp is an autouse fixture)

URL = "/api/v1/sync/commands"


@DB
@pytest.mark.asyncio
async def test_version_check_sees_changes_the_client_has_not_read_int013():
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.master import Material, MaterialType, Supplier, UnitOfMeasure
    from app.models.procurement_suggestion import SupplierItemPrice
    from app.services.ecosystem_feed import sequence_pending
    env = await seed()
    s = env["s"]
    async with AsyncSessionLocal() as db:
        sup = Supplier(code=f"SUP-{s}", name=f"POVU surfactant supplier {s}")
        mat = Material(code=f"RM-SLES-{s}", name=f"SLES 70 % {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        db.add_all([sup, mat])
        await db.flush()
        price = SupplierItemPrice(supplier_id=sup.id, material_id=mat.id, unit_price=180, currency="KES")
        db.add(price)
        await db.commit()
        from app.models.company import Company
        co = (await db.execute(select(Company).limit(1))).scalar_one()
        await sequence_pending(db, co.id)
        await db.commit()
        pid = price.id
        price.unit_price = 181                       # a committed change nobody has read from the feed
        await db.commit()
    prop = {"price": {"amount": "190.00", "currency": "KES"}, "per": {"value": "1", "unit": "kg"}, "effective_from": "2027-01-01"}
    target = {"entity": "supplier_price", "id": str(pid)}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(URL, json=env["cmd"]("supplier_price.propose", prop, target=target, expected_version=1), headers=env["hdr"])
        assert r.status_code == 409 and r.json()["code"] == "version_conflict" and r.json()["current_version"] == 2, r.text
        r = await c.post(URL, json=env["cmd"]("supplier_price.propose", prop, target=target, expected_version=2), headers=env["hdr"])
        assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text


@DB
@pytest.mark.asyncio
async def test_concurrent_identical_commands_apply_once_and_keys_are_per_company_int014():
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_identity import ServiceAccount
    from tests.m60_g2_support import token
    env = await seed()
    doc = env["cmd"]("stock.movement", env["move"]("in", 50))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=120) as c:
        rs = await asyncio.gather(*[c.post(URL, json=doc, headers=env["hdr"]) for _ in range(60)])
        assert {r.status_code for r in rs} == {200}, [r.text for r in rs if r.status_code != 200][:2]
        assert sorted(r.headers["Idempotent-Replay"] for r in rs).count("false") == 1
        assert len({r.json()["record_id"] for r in rs}) == 1 and all(r.json()["status"] == "applied" for r in rs)
        assert await stock_qty(env["ids"]) == Decimal("50")

        # the same key in another company is a different command (no 500)
        async with AsyncSessionLocal() as db:
            co = Company(name=f"Synthetic second {env['s']}", short_code=f"S{env['s']}")
            db.add(co)
            await db.flush()
            db.add(ServiceAccount(name="PackLab B", client_id=f"packlab-b-{env['s']}", app="packlab", company_id=co.id,
                                  scopes=["commands.write"]))
            await db.commit()
            other = str(co.id)
        hdr_b = {"Authorization": f"Bearer {token(str(uuid4()), azp=f'packlab-b-{env['s']}', scope='commands.write')}"}
        doc_b = {**doc, "command_id": str(uuid4()), "company_id": other}
        r = await c.post(URL, json=doc_b, headers=hdr_b)
        assert r.status_code == 200 and r.headers["Idempotent-Replay"] == "false", r.text
        r2 = await c.post(URL, json=doc_b, headers=hdr_b)
        assert r2.headers["Idempotent-Replay"] == "true"


@DB
@pytest.mark.asyncio
async def test_retryable_failure_is_not_stored_and_resend_runs_again_int021(monkeypatch):
    from app.main import app
    from app.services import ecosystem_commands as ec
    env = await seed()
    doc = env["cmd"]("stock.movement", env["move"]("in", 7))
    real, calls = ec._apply, []

    async def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("synthetic lock timeout")
        return await real(*a, **k)
    monkeypatch.setattr(ec, "_apply", flaky)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(URL, json=doc, headers=env["hdr"])
        assert r.status_code == 200 and r.json()["status"] == "rejected" and r.json()["error"]["retryable"] is True
        assert await stock_qty(env["ids"]) == 0
        r = await c.post(URL, json=doc, headers=env["hdr"])
        assert r.json()["status"] == "applied" and r.headers["Idempotent-Replay"] == "false" and await stock_qty(env["ids"]) == 7
        r = await c.post(URL, json=doc, headers=env["hdr"])
        assert r.headers["Idempotent-Replay"] == "true" and await stock_qty(env["ids"]) == 7
