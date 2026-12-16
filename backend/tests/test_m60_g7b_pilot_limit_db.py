"""M60 G7b task 1: the pilot batch maximum (250 kg or 2000 pcs by default, configurable per company). Disposable DB (ECO_DB=1)."""
import uuid
from datetime import datetime, timedelta, timezone

from m60_g7_kit import DB, _env, client, company_db, sql, world  # noqa: F401
from test_m60_g7_pilot_db import _release

R, P = "/api/v1/recipes", "/api/v1/production/orders"


def _body(x, qty, uom):
    now = datetime.now(timezone.utc)
    return {"order_no": f"PL-{x['s']}-{uuid.uuid4().hex[:6]}", "product_id": x["prod"], "recipe_id": x["recipe"], "planned_quantity": qty,
            "uom": uom, "order_type": "PILOT", "target_warehouse_id": x["dst"], "source_warehouse_id": x["src"],
            "scheduled_start": now.isoformat(), "scheduled_end": (now + timedelta(hours=4)).isoformat()}


async def _post(c, x, qty, uom):
    return await c.post(P + "/", json=_body(x, qty, uom))


def _code(r):
    d = r.json().get("detail")
    return d.get("code") if isinstance(d, dict) else d


@DB
async def test_default_limits_mass_and_count(world):
    x = await _release(world, "L1")
    async with client(world["buyer"]) as cb:
        lim = (await cb.get(f"{R}/pilot/limits")).json()
        assert lim == {"max_mass_kg": "250", "max_count_pcs": "2000", "is_default": True}
        r = await _post(cb, x, "250.001", "KG")
        assert r.status_code == 422 and _code(r) == "pilot_batch_too_large"
        assert "250 kg" in r.json()["detail"]["message"]
        assert (await _post(cb, x, "250", "KG")).status_code == 201
        r = await _post(cb, x, "250001", "G")
        assert r.status_code == 422 and _code(r) == "pilot_batch_too_large"
        assert (await _post(cb, x, "250000", "G")).status_code == 201
        r = await _post(cb, x, "2001", "PCS")
        assert r.status_code == 422 and _code(r) == "pilot_batch_too_large"
        assert (await _post(cb, x, "2000", "PCS")).status_code == 201
        assert _code(await _post(cb, x, "1", "PALLET")) == "pilot_uom_unsupported"
        # a regular order is not limited by the pilot maximum
        reg = {**_body(x, "251", "KG"), "order_type": "REGULAR"}
        assert (await cb.post(P + "/", json=reg)).status_code == 201


@DB
async def test_volume_counts_as_kg_unless_the_product_has_a_density(world):
    from app.models.bom import BOMConversionProfile
    x = await _release(world, "L2")
    async with client(world["buyer"]) as cb:
        assert _code(await _post(cb, x, "250.5", "L")) == "pilot_batch_too_large"       # 1 L = 1 kg without density
        assert (await _post(cb, x, "250", "L")).status_code == 201
        assert (await _post(cb, x, "250000", "ML")).status_code == 201
        async with company_db(world["A"]) as db:
            db.add(BOMConversionProfile(profile_code=f"CP-{x['s']}", profile_name="POVU dishwash fill", target_product_id=uuid.UUID(x["prod"]),
                                        density_g_per_ml="1.2", is_active=True))
            await db.commit()
        assert _code(await _post(cb, x, "209", "L")) == "pilot_batch_too_large"          # 209 L x 1.2 = 250.8 kg
        assert (await _post(cb, x, "208", "L")).status_code == 201                       # 249.6 kg


@DB
async def test_limits_are_configurable_per_company_and_permission_gated(world):
    x = await _release(world, "L3")
    async with client(world["buyer"]) as cb, client(world["qa"]) as qa:
        assert (await qa.put(f"{R}/pilot/limits", json={"max_mass_kg": "0", "max_count_pcs": "500"})).status_code == 422
        ok = await qa.put(f"{R}/pilot/limits", json={"max_mass_kg": "100", "max_count_pcs": "500"})
        assert ok.status_code == 200 and ok.json() == {"max_mass_kg": "100", "max_count_pcs": "500", "is_default": False}
        assert _code(await _post(cb, x, "101", "KG")) == "pilot_batch_too_large"
        assert (await _post(cb, x, "100", "KG")).status_code == 201
        assert _code(await _post(cb, x, "501", "PCS")) == "pilot_batch_too_large"
        # raise it again: the larger pilot is allowed
        assert (await qa.put(f"{R}/pilot/limits", json={"max_mass_kg": "300", "max_count_pcs": "2000"})).status_code == 200
        assert (await _post(cb, x, "300", "KG")).status_code == 201
        assert len(await sql("SELECT 1 FROM pilot_batch_limits")) == 1
