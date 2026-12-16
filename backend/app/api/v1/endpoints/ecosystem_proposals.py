"""M57.S03.T004 staff decisions on specialist proposals queued by the command API (pending_approval).

GET  /api/v1/ecosystem-proposals?status=pending|decided   (procurement.view / bom.view / products.view per type)
POST /api/v1/ecosystem-proposals/{command_id}/decide {approve, note}
Four-eyes: the decider holds the type's ERP right (procurement.create / bom.create / products.edit) and is not the person who issued
the command. Effects of an approval:
- crosswalk.link: an explicit mapping ERP UUID + code <-> specialist id (never by name); the ERP record must exist with exactly that
  id and code; one active mapping per (system, entity, external id) - a different ERP record for the same external id is refused.
- supplier_price.propose: the supplier price becomes the proposed amount/currency/unit/effective date (its revision history keeps
  the old one; the change feed publishes it).
- bom.propose_draft: a real DRAFT BOM is created (never released) and its id is the record_id of the result (M60 INT-018).
M60: expected_version and the payload digest are kept at submit; an approval whose target changed since is `stale` (nothing is
changed, the proposer must re-evaluate); price amounts are normalized per `per` into the ERP price unit; the row is locked while
deciding (a second decision gets 409); the list needs the view right of each proposal's own area.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import has_permission
from app.core.deps import get_current_user
from app.db.session import get_db

router = APIRouter()
_ERP_TABLES = {"product": ("Product", "sku"), "material": ("Material", "code"), "packaging_item": ("Material", "code"),
               "supplier": ("Supplier", "code"), "warehouse": ("Warehouse", "code")}


PROPOSAL_TYPES = ('supplier_price.propose', 'bom.propose_draft', 'crosswalk.link')   # stock.* commands wait in stock_adjustments


class DecisionIn(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=500)


def _out(c, names: dict | None = None) -> dict:
    return {"command_id": str(c.id), "type": c.type, "status": c.status, "decision": c.decision, "payload": c.payload,
            "issued_by_subject": c.issued_by_subject, "issued_by_name": (names or {}).get(c.issued_by_subject), "received_at": c.received_at.isoformat() if c.received_at else None,
            "decided_at": c.decided_at.isoformat() if c.decided_at else None}


def _err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message})


LIST_RIGHTS = {"supplier_price.propose": "procurement.view", "bom.propose_draft": "bom.view", "crosswalk.link": "products.view"}


@router.get("")
async def list_proposals(status: str = "pending", db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """INT-034: each proposal type needs the view right of its own area (price: procurement.view, BOM: bom.view, crosswalk:
    products.view); a type the caller may not view is neither listed nor its payload returned."""
    from app.models.ecosystem_sync import SyncCommand
    allowed = [t for t, right in LIST_RIGHTS.items() if has_permission(user, right)]
    if not allowed:
        raise _err(403, "forbidden", "Viewing proposals needs procurement, BOM or product view rights.")
    q = select(SyncCommand).where(SyncCommand.status == "pending_approval", SyncCommand.type.in_(allowed))
    q = q.where(SyncCommand.decision.is_(None) if status == "pending" else SyncCommand.decision.isnot(None))
    rows = (await db.execute(q.order_by(SyncCommand.received_at.desc()).limit(200))).scalars().all()
    # the proposer by name: issued_by is an IdP subject linked to an ERP user (checked on receipt)
    from app.models.ecosystem_identity import IdentityLink
    from app.models.user import User
    subjects = {c.issued_by_subject for c in rows}
    names = dict((await db.execute(select(IdentityLink.subject, User.full_name).join(User, User.id == IdentityLink.user_id)
                                   .where(IdentityLink.subject.in_(subjects)))).all()) if subjects else {}
    return [_out(c, names) for c in rows]


async def _company(db: AsyncSession, cmd):
    """The company the command belongs to (sync_commands.company_id is the tenant column, not a mapped attribute)."""
    from sqlalchemy import text
    return (await db.execute(text("SELECT company_id FROM sync_commands WHERE id = :i"), {"i": cmd.id})).scalar()


async def _crosswalk(db: AsyncSession, cmd, user_id) -> None:
    import app.models.master as master
    from app.models.ecosystem_sync import EcosystemCrosswalk
    from app.services.ecosystem_contract import validate
    p = cmd.payload
    try:
        validate("crosswalk", p)
    except HTTPException:
        raise _err(422, "invalid_crosswalk", "The proposal is not a valid contract crosswalk.")
    if p["entity"] not in _ERP_TABLES:
        raise _err(422, "invalid_crosswalk", "Crosswalks link products, materials, packaging items, suppliers or warehouses.")
    model_name, code_attr = _ERP_TABLES[p["entity"]]
    rec = await db.get(getattr(master, model_name), uuid.UUID(p["erp"]["id"]))
    if rec is None or getattr(rec, code_attr) != p["erp"]["code"]:
        raise _err(422, "erp_record_mismatch", "No ERP record has exactly this id and code.")
    taken = (await db.execute(select(EcosystemCrosswalk).where(
        EcosystemCrosswalk.system == p["system"], EcosystemCrosswalk.entity == p["entity"],
        EcosystemCrosswalk.external_id == p["external_id"]))).scalar_one_or_none()
    if taken is not None and taken.erp_id != rec.id and taken.status == "active":
        raise _err(409, "crosswalk_conflict", "This specialist id is already linked to another ERP record.")
    if taken is not None:
        taken.erp_id, taken.erp_code, taken.status, taken.linked_by, taken.command_id = rec.id, p["erp"]["code"], "active", user_id, cmd.id
    else:
        db.add(EcosystemCrosswalk(id=uuid.uuid4(), entity=p["entity"], erp_id=rec.id, erp_code=p["erp"]["code"], system=p["system"],
                                  external_id=p["external_id"], status="active", linked_by=user_id, command_id=cmd.id))


async def _price(db: AsyncSession, cmd, user_id) -> None:
    """INT-020: the proposed amount is per `per.value` `per.unit`; the ERP price is per ONE ERP unit of the material
    (250 USD per 100 kg = 2.5 USD/kg). Units of another dimension are refused (unit_mismatch)."""
    from decimal import Decimal

    from app.models.master import Material
    from app.models.procurement_suggestion import SupplierItemPrice
    from app.services import ecosystem_stock as es
    from app.services.ecosystem_commands import CommandError
    price = await db.get(SupplierItemPrice, cmd.target_id) if cmd.target_id else None
    if price is None:
        raise _err(422, "unknown_target", "The proposal does not name an existing supplier price.")
    material = await db.get(Material, price.material_id)
    p = cmd.payload
    per = p.get("per") or {"value": "1", "unit": es.ERP_UOM_TO_WIRE.get(getattr(material.uom, "value", material.uom), "kg")}
    try:
        per_qty = es.convert_exact(Decimal(per["value"]), per["unit"], material.uom)
    except CommandError as exc:
        raise _err(422, "unit_mismatch", exc.detail)
    if per_qty <= 0:
        raise _err(422, "invalid_price", "The price quantity (per) must be greater than zero.")
    price.unit_price, price.currency = (Decimal(p["price"]["amount"]) / per_qty).quantize(Decimal("0.0001")), p["price"]["currency"]
    price.uom = getattr(material.uom, "value", str(material.uom))
    if p.get("effective_from"):
        price.valid_from = date.fromisoformat(p["effective_from"])
    price.changed_by = user_id


@router.post("/{command_id}/decide")
async def decide(command_id: uuid.UUID, body: DecisionIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.ecosystem_identity import IdentityLink
    from app.models.ecosystem_sync import SyncCommand
    from app.services.ecosystem_commands import RIGHTS, current_version
    from app.services.ecosystem_contract import canonical_sha256
    from app.services.ecosystem_feed import lock_target, sequence_pending
    # INT-022: the row is locked, so a second concurrent decision waits and then sees the first one (409 already_decided)
    cmd = (await db.execute(select(SyncCommand).where(SyncCommand.id == command_id).with_for_update()
                            .execution_options(populate_existing=True))).scalar_one_or_none()
    if cmd is None or cmd.status != "pending_approval" or cmd.type not in PROPOSAL_TYPES:
        raise HTTPException(404, detail="Proposal not found")
    if cmd.decision is not None:
        raise _err(409, "already_decided", "This proposal has already been decided.")
    if not has_permission(user, RIGHTS[cmd.type]):
        raise _err(403, "forbidden", "You lack the ERP right for this proposal.")
    # M57.S03.T009 (found in the real-app run): resolving the proposer through the active IdP config answered 401 when no company
    # IdP was configured (or it had been changed), so no proposal could be decided. Independence only needs "is the decider linked
    # to this subject", under any issuer, which is also the stricter check.
    proposers = (await db.execute(select(IdentityLink.user_id).where(IdentityLink.subject == cmd.issued_by_subject))).scalars().all()
    if user.id in proposers:
        raise _err(403, "independent_approval_required", "The person who proposed it cannot also approve it.")
    from app.crud import audit as audit_crud
    if body.approve:
        if cmd.payload_digest and canonical_sha256(cmd.payload) != cmd.payload_digest:
            raise _err(409, "payload_changed", "The stored proposal no longer matches what was submitted; it cannot be approved.")
        have = None
        if cmd.target_id and cmd.expected_version is not None:
            # INT-019/159: the target may have changed since the client read it (commit-ordered feed version, sequenced first)
            company_id = await _company(db, cmd)
            await lock_target(db, company_id, cmd.target_id)           # INT-R007: wait for an uncommitted writer, then hold the row
            await sequence_pending(db, company_id)
            have = await current_version(db, company_id, cmd.target_id)
        if have is not None and have != cmd.expected_version:
            cmd.decision, cmd.decided_by, cmd.decided_at = "stale", user.id, datetime.now(timezone.utc)
            cmd.result = {"command_id": str(cmd.id), "status": "rejected",
                          "error": {"error": "The record changed since the proposal was made; re-evaluate and propose again.",
                                    "code": "version_conflict", "detail": "The record changed since the proposal was made; "
                                    "re-evaluate and propose again.", "retryable": False, "correlation_id": str(cmd.id),
                                    "current_version": have}}
            await audit_crud.log_event(db, event_type="ECOSYSTEM_PROPOSAL_STALE", actor_id=user.id, actor_email=getattr(user, "email", None),
                                       target_type="sync_command", target_id=str(cmd.id),
                                       target_name=f"{cmd.type} stale (expected {cmd.expected_version}, now {have})"[:255])
            await db.commit()
            return {**_out(cmd), "needs_reevaluation": True, "current_version": have}
    record = None
    if body.approve:
        if cmd.type == "crosswalk.link":
            await _crosswalk(db, cmd, user.id)
        elif cmd.type == "supplier_price.propose":
            await _price(db, cmd, user.id)
        elif cmd.type == "bom.propose_draft":
            from app.services.ecosystem_bom import CONTRACT_CODES, create_draft
            try:
                record = await create_draft(db, cmd, user.id)     # INT-018: a real DRAFT BOM, or the approval fails
            except HTTPException as exc:
                if exc.status_code != 422:
                    raise
                # the ERP changed since submission (e.g. the PackLab spec is no longer approved): the proposal can never be approved
                # as sent, so it is closed as rejected with the contract code and the proposer's replay learns why
                d = exc.detail if isinstance(exc.detail, dict) else {}
                code, msg = CONTRACT_CODES.get(d.get("code"), "validation_failed"), d.get("message") or "The proposal is not valid."
                cmd.decision, cmd.decided_by, cmd.decided_at = "rejected", user.id, datetime.now(timezone.utc)
                cmd.result = {"command_id": str(cmd.id), "status": "rejected",
                              "error": {"error": msg, "code": code, "detail": msg, "retryable": False, "correlation_id": str(cmd.id)}}
                await audit_crud.log_event(db, event_type="ECOSYSTEM_PROPOSAL_INVALID", actor_id=user.id,
                                           actor_email=getattr(user, "email", None), target_type="sync_command",
                                           target_id=str(cmd.id), target_name=f"{cmd.type} invalid: {code}"[:255])
                await db.commit()
                raise
    cmd.decision, cmd.decided_by, cmd.decided_at = ("approved" if body.approve else "rejected"), user.id, datetime.now(timezone.utc)
    # the decision becomes the stored command_result, so the client's replay of the same idempotency key learns the outcome
    if body.approve:
        res = {"command_id": str(cmd.id), "status": "applied"}
        if cmd.type == "supplier_price.propose" and cmd.target_id:   # the new version arrives in the feed (sequenced after commit)
            res.update(entity="supplier_price", record_id=str(cmd.target_id))
        if record is not None:
            res.update(entity="bom", record_id=str(record))
    else:
        res = {"command_id": str(cmd.id), "status": "rejected",
               "error": {"error": "rejected", "code": "forbidden", "retryable": False, "correlation_id": str(cmd.id),
                         "detail": ("Rejected by an ERP reviewer. " + (body.note or "")).strip()[:500]}}
    cmd.result = res
    await audit_crud.log_event(db, event_type="ECOSYSTEM_PROPOSAL_DECIDED", actor_id=user.id, actor_email=getattr(user, "email", None),
                               target_type="sync_command", target_id=str(cmd.id), target_name=f"{cmd.type} {cmd.decision} {body.note}"[:255])
    await db.commit()
    return _out(cmd)
