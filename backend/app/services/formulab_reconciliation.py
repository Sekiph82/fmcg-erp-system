"""M60 (INT-118 / C5): continuous reconciliation between the ERP and FormuLab, with a report and an alarm, never an auto-fix.

Ownership: the ERP wins prices, suppliers, stock and the crosswalk of its own records; FormuLab wins formula content. FormuLab only
READS the ERP feed (it never writes ERP-owned records), so a mismatch shows as: (1) feed_lag: a FormuLab service account reads the
change feed too slowly (its copy of ERP prices / suppliers / stock is stale); (2) formula_drift: the ERP recipe of an imported
release no longer equals the released composition (FormuLab wins: the recipe must be restored from the release); (3)
price_proposal_conflict: a FormuLab supplier-price proposal waiting for approval differs from the price the ERP holds (ERP wins:
decide the proposal, nothing is changed here); (4) crosswalk_conflict: a crosswalk row in conflict or whose ERP code changed.
Findings are stored once per condition, the responsible manager gets one alarm, a finding clears itself when the condition is gone
(no data is ever changed here). Runs every few minutes in the worker (the feed is near real time) and on demand."""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)
LAG_EVENTS = 500            # events a FormuLab service account may be behind the feed head
STALE_MINUTES = 30          # ... or minutes without a feed read while changes wait
OWNERS = {"feed_lag": "users.edit", "formula_drift": "recipe.approve", "price_proposal_conflict": "procurement.edit",
          "crosswalk_conflict": "products.edit"}


def composition_fingerprint(items) -> str:
    """sha256 over the recipe's (material, quantity) lines: what was released must be what is produced."""
    body = "\n".join(sorted(f"{i.material_id}:{Decimal(i.quantity):.4f}" for i in items))
    return hashlib.sha256(body.encode()).hexdigest()


async def _detect(db: AsyncSession) -> list[dict]:
    from app.models.ecosystem_identity import ServiceAccount
    from app.models.ecosystem_imports import FormulaReleaseImport
    from app.models.ecosystem_sync import EcosystemCrosswalk, SyncCommand
    from app.models.recipe import Recipe, RecipeItem
    out: list[dict] = []
    now = datetime.now(timezone.utc)

    head = (await db.execute(text("SELECT COALESCE(max(sequence), 0) + count(*) FILTER (WHERE sequence IS NULL) FROM sync_change_events"))).scalar() or 0
    for sa in (await db.execute(select(ServiceAccount).where(ServiceAccount.app == "formulab", ServiceAccount.is_active.is_(True)))).scalars():
        lag = max(int(head) - int(sa.last_feed_sequence or 0), 0)
        stale = lag > 0 and (sa.last_feed_at is None or sa.last_feed_at < now - timedelta(minutes=STALE_MINUTES))
        if lag > LAG_EVENTS or stale:
            out.append({"ref": f"feed_lag:{sa.id}", "kind": "feed_lag", "record_type": "service_account", "record_id": str(sa.id),
                        "detail": {"service_account": sa.name, "lag_events": lag, "last_feed_at": sa.last_feed_at.isoformat() if sa.last_feed_at else None,
                                   "owner": "ERP", "rule": "ERP wins prices, suppliers, stock: FormuLab must read the feed to catch up"}})

    rows = (await db.execute(select(FormulaReleaseImport, Recipe).join(Recipe, Recipe.id == FormulaReleaseImport.recipe_id)
                             .where(FormulaReleaseImport.composition_sha256.is_not(None)))).all()
    for imp, recipe in rows:
        items = (await db.execute(select(RecipeItem).where(RecipeItem.recipe_id == recipe.id))).scalars().all()
        if composition_fingerprint(items) != imp.composition_sha256:
            out.append({"ref": f"formula_drift:{imp.id}", "kind": "formula_drift", "record_type": "recipe", "record_id": str(recipe.id),
                        "detail": {"formula_code": imp.formula_code, "version_number": imp.version_number, "release_id": str(imp.release_id),
                                   "recipe_status": getattr(recipe.status, "value", recipe.status), "owner": "FormuLab",
                                   "rule": "FormuLab wins formula content: restore the recipe from the release; nothing was changed automatically"}})

    from app.models.procurement_suggestion import SupplierItemPrice
    for cmd in (await db.execute(select(SyncCommand).where(SyncCommand.type == "supplier_price.propose", SyncCommand.status == "pending_approval",
                                                           SyncCommand.decision.is_(None), SyncCommand.target_id.is_not(None)))).scalars():
        cur = await db.get(SupplierItemPrice, cmd.target_id)
        try:
            proposed = Decimal(str((cmd.payload or {})["price"]["amount"]))
        except (KeyError, TypeError, ArithmeticError):
            continue
        # the ERP price changed AFTER FormuLab proposed (and differs from the proposal): the proposal is stale, the ERP price wins
        if cur is not None and cur.updated_at is not None and cur.updated_at > cmd.received_at and Decimal(cur.unit_price) != proposed:
            out.append({"ref": f"price_proposal_conflict:{cmd.id}", "kind": "price_proposal_conflict", "record_type": "supplier_price",
                        "record_id": str(cur.id), "detail": {"proposal_id": str(cmd.id), "erp_price": str(cur.unit_price),
                                                              "proposed_price": str(proposed), "owner": "ERP",
                                                              "rule": "ERP wins prices: the ERP price changed after the proposal; decide the proposal, nothing is changed automatically"}})

    for cw in (await db.execute(select(EcosystemCrosswalk).where(EcosystemCrosswalk.system == "formulab"))).scalars():
        code = None
        if cw.entity in ("material", "packaging_item"):
            from app.models.master import Material
            code = (await db.execute(select(Material.code).where(Material.id == cw.erp_id))).scalar_one_or_none()
        elif cw.entity == "product":
            from app.models.master import Product
            code = (await db.execute(select(Product.sku).where(Product.id == cw.erp_id))).scalar_one_or_none()
        if cw.status == "conflict" or (cw.status == "active" and code is not None and code != cw.erp_code):
            out.append({"ref": f"crosswalk_conflict:{cw.id}", "kind": "crosswalk_conflict", "record_type": "crosswalk", "record_id": str(cw.id),
                        "detail": {"entity": cw.entity, "external_id": cw.external_id, "crosswalk_erp_code": cw.erp_code, "erp_code_now": code,
                                   "status": cw.status, "owner": "ERP", "rule": "ERP wins its codes: re-link through crosswalk.link"}})
    return out


async def run(db: AsyncSession) -> dict:
    """Detect, store, alarm once per finding, clear what is no longer true. Changes no business data."""
    from app.models.formula_chain import ReconciliationFinding
    from app.services.notifications_service import notify_permission_holders
    found = {f["ref"]: f for f in await _detect(db)}
    existing = {r.ref: r for r in (await db.execute(select(ReconciliationFinding).where(ReconciliationFinding.status.in_(("open", "acknowledged", "cleared"))))).scalars()}
    now = datetime.now(timezone.utc)
    new = 0
    for ref, f in found.items():
        row = existing.get(ref)
        alarm = row is None or row.status == "cleared"
        if row is None:
            row = ReconciliationFinding(ref=ref, kind=f["kind"], record_type=f["record_type"], record_id=f["record_id"], detail=f["detail"],
                                        status="open", first_seen_at=now, last_seen_at=now)
            db.add(row)
        else:
            if row.status == "cleared":
                row.status, row.alarmed_at, row.cleared_at = "open", None, None
            row.detail, row.last_seen_at = f["detail"], now
        if alarm:
            new += 1
            row.alarmed_at = now
            await db.flush()
            try:
                await notify_permission_holders(
                    db, OWNERS[f["kind"]], f"FormuLab reconciliation: {f['kind'].replace('_', ' ')}",
                    f"{f['detail'].get('rule')}. Details: {f['record_type']} {f['record_id']}.", reference_type="reconciliation", reference_id=ref,
                    module="integrations")
            except Exception:
                log.exception("reconciliation alarm failed")
    cleared = 0
    for ref, row in existing.items():
        if ref not in found and row.status in ("open", "acknowledged"):
            row.status, row.cleared_at = "cleared", now
            cleared += 1
    await db.commit()
    return {"open": len(found), "new_alarms": new, "cleared": cleared}


async def run_reconciliation_loop(interval: float = 300.0) -> None:
    import asyncio

    from app.core.tenant_context import each_company
    from app.db.session import AsyncSessionLocal
    while True:
        async for _company in each_company():
            try:
                async with AsyncSessionLocal() as db:
                    await run(db)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("formulab reconciliation failed")
        await asyncio.sleep(interval)
