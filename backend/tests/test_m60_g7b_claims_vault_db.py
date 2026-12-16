"""M60 G7b task 3: an approved-claims change asks the Brand Vault for updated label text (idempotent, erp_ref = ERP request id), with
the internal flag fallback while the Vault is not set up. Disposable DB (ECO_DB=1); the Vault is an in-process stub of POST /v1/requests."""
import json
import uuid
from datetime import datetime, timezone

import httpx

from m60_g7_kit import DB, _env, client, company_db, sql, world  # noqa: F401  (world, _env are fixtures)
from test_m60_g7_claims_db import _apply
from test_m60_g7_pilot_db import _release

A = {"claim": "Kills 99.9% of germs", "status": "supported"}
B = {"claim": "Removes grease in cold water", "status": "supported_with_conditions", "conditions": ["light soiling"]}
C = {"claim": "Gentle on hands", "status": "supported"}


class StubVault:
    """Records what the ERP sends to the Vault's request endpoint; can be taken down."""
    def __init__(self):
        self.seen, self.down = [], False

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("vault down")
        assert request.method == "POST" and request.url.path == "/v1/requests", (request.method, request.url.path)
        body = json.loads(request.content)
        self.seen.append(body)
        return httpx.Response(201, json={"id": 100 + len(self.seen)})


class _Net(httpx.AsyncBaseTransport):
    def __init__(self, stub):
        self.stub = stub

    async def handle_async_request(self, request):
        return await self.stub(request)


async def _vault_requests(sku):
    return await sql("SELECT id, type, source, status, vault_request_id, push_pending, trigger_key, payload FROM vault_requests "
                     "WHERE sku=:s AND type='label_text_update' ORDER BY created_at", s=sku)


async def _label_flags(prod):
    return (await sql("SELECT count(*) FROM claim_use_flags WHERE product_id=:p AND kind='label_text_update'", p=uuid.UUID(prod)))[0][0]


@DB
async def test_without_a_vault_the_claims_change_keeps_the_internal_flag(world):
    x = await _release(world, "v0")
    await _apply(world, x, {"approved_claim_details": [A, B]})
    sku = (await sql("SELECT sku FROM products WHERE id=:i", i=uuid.UUID(x["prod"])))[0][0]
    assert await _label_flags(x["prod"]) == 1                 # fallback: flag + notice for the brand manager
    assert await _vault_requests(sku) == []


@DB
async def test_with_the_vault_a_claims_change_creates_one_idempotent_label_text_request(world):
    from app.core import provider_http
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import brand_vault_service as bv, provider_credentials as pc
    stub = StubVault()
    provider_http.set_test_transport(_Net(stub))
    try:
        with company_context(world["A"]):
            async with AsyncSessionLocal() as db:
                await pc.save(db, "brand_vault", {"base_url": "http://vault.test", "api_key": "k" * 24, "webhook_secret": "s" * 24}, None)
                await db.commit()
        x = await _release(world, "v1")
        pid = uuid.UUID(x["prod"])
        sku = (await sql("SELECT sku FROM products WHERE id=:i", i=pid))[0][0]
        # 1. first claims arrive: one request, pushed with the ERP request id as erp_ref; no internal flag
        await _apply(world, x, {"approved_claim_details": [A, B]})
        rows = await _vault_requests(sku)
        assert len(rows) == 1 and rows[0][2] == "trigger" and rows[0][3] == "open"
        assert rows[0][4] == 101 and rows[0][5] is False
        sent = stub.seen[0]
        assert sent["type"] == "label_text_update" and sent["sku"] == sku and sent["erp_ref"] == str(rows[0][0])
        assert [c["claim"] for c in sent["payload"]["approved_claims"]] == ["Kills 99.9% of germs", "Removes grease in cold water"]
        assert sent["payload"]["added"] == ["Kills 99.9% of germs", "Removes grease in cold water"]
        assert await _label_flags(x["prod"]) == 0
        # 2. the same state asked again: nothing new (idempotent)
        async with company_db(world["A"]) as db:
            assert await bv.request_label_text_update(db, pid, {"added": [], "changed": [], "withdrawn": []}) is None
            await db.commit()
        assert len(await _vault_requests(sku)) == 1 and len(stub.seen) == 1
        # 3. a later change (A withdrawn): a second request with the new claim set
        await _apply(world, x, {"approved_claim_details": [B]}, minutes=5)
        rows = await _vault_requests(sku)
        assert len(rows) == 2 and rows[0][6] != rows[1][6]
        assert stub.seen[1]["payload"]["withdrawn"] == ["Kills 99.9% of germs"]
        assert [c["claim"] for c in stub.seen[1]["payload"]["approved_claims"]] == ["Removes grease in cold water"]
        # 4. Vault down: the request is kept and pushed later, still with its erp_ref
        stub.down = True
        await _apply(world, x, {"approved_claim_details": [B, C]}, minutes=10)
        rows = await _vault_requests(sku)
        assert len(rows) == 3 and rows[2][4] is None and rows[2][5] is True
        stub.down = False
        async with company_db(world["A"]) as db:
            assert await bv.push_pending_requests(db) >= 1
            await db.commit()
        rows = await _vault_requests(sku)
        assert rows[2][4] is not None and rows[2][5] is False and stub.seen[-1]["erp_ref"] == str(rows[2][0])
        assert await _label_flags(x["prod"]) == 0
        # 5. the periodic trigger scan does not raise a second request for a product whose claims live in product_claims
        from app.models.ecosystem_imports import FormulaReleaseImport
        from app.models.recipe import Recipe, RecipeStatus
        async with company_db(world["A"]) as db:
            imp = await db.get(FormulaReleaseImport, uuid.UUID(x["imp"]))
            r2 = Recipe(product_id=pid, version="FL3", name="POVU FL3", status=RecipeStatus.DRAFT, is_active=True)
            db.add(r2)
            await db.flush()
            now = datetime.now(timezone.utc)
            imp.approved_claims = ["Kills 99.9% of germs"]
            db.add(FormulaReleaseImport(release_id=uuid.uuid4(), recipe_id=r2.id, product_id=pid, formula_id="f1", formula_code=imp.formula_code + "b",
                                        version_id="v3", version_number=3, content_sha256="b" * 64, approver_subject="fl-approver",
                                        approver_user_id=imp.approver_user_id, approved_at=now, released_at=now + __import__("datetime").timedelta(days=1),
                                        service_account_id=imp.service_account_id, approved_claims=["Kills 99.9% of germs", "Gentle on hands"]))
            await db.commit()
        async with company_db(world["A"]) as db:
            out = await bv.scan_triggers(db)
            await db.commit()
        assert out["claims"] == 0 and len(await _vault_requests(sku)) == 3
    finally:
        provider_http.set_test_transport(None)
