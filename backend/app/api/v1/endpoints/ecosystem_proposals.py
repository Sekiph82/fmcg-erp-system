"""M57.S03.T004 staff decisions on specialist proposals queued by the command API (pending_approval).

GET  /api/v1/ecosystem-proposals?status=pending|decided   (products.view)
POST /api/v1/ecosystem-proposals/{command_id}/decide {approve, note}
Four-eyes: the decider holds the type's ERP right (procurement.create / bom.create / products.edit) and is not the person who issued
the command. Effects of an approval:
- crosswalk.link: an explicit mapping ERP UUID + code <-> specialist id (never by name); the ERP record must exist with exactly that
  id and code; one active mapping per (system, entity, external id) - a different ERP record for the same external id is refused.
- supplier_price.propose: the supplier price becomes the proposed amount/currency/unit/effective date (its revision history keeps
  the old one; the change feed publishes it).
- bom.propose_draft: recorded as accepted for the BOM team (ERP creates and releases BOMs in its own BOM process).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import has_permission
from app.core.deps import get_current_user, require_permission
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


@router.get("", dependencies=[Depends(require_permission("products", "view"))])
async def list_proposals(status: str = "pending", db: AsyncSession = Depends(get_db)):
    from app.models.ecosystem_sync import SyncCommand
    q = select(SyncCommand).where(SyncCommand.status == "pending_approval", SyncCommand.type.in_(tuple(PROPOSAL_TYPES)))
    q = q.where(SyncCommand.decision.is_(None) if status == "pending" else SyncCommand.decision.isnot(None))
    rows = (await db.execute(q.order_by(SyncCommand.received_at.desc()).limit(200))).scalars().all()
    # the proposer by name: issued_by is an IdP subject linked to an ERP user (checked on receipt)
    from app.models.ecosystem_identity import IdentityLink
    from app.models.user import User
    subjects = {c.issued_by_subject for c in rows}
    names = dict((await db.execute(select(IdentityLink.subject, User.full_name).join(User, User.id == IdentityLink.user_id)
                                   .where(IdentityLink.subject.in_(subjects)))).all()) if subjects else {}
    return [_out(c, names) for c in rows]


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
    from decimal import Decimal

    from app.models.procurement_suggestion import SupplierItemPrice
    price = await db.get(SupplierItemPrice, cmd.target_id) if cmd.target_id else None
    if price is None:
        raise _err(422, "unknown_target", "The proposal does not name an existing supplier price.")
    p = cmd.payload
    price.unit_price, price.currency = Decimal(p["price"]["amount"]), p["price"]["currency"]
    price.uom = (p.get("per") or {}).get("unit") or price.uom
    if p.get("effective_from"):
        price.valid_from = date.fromisoformat(p["effective_from"])
    price.changed_by = user_id


@router.post("/{command_id}/decide")
async def decide(command_id: uuid.UUID, body: DecisionIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.ecosystem_identity import IdentityLink
    from app.models.ecosystem_sync import SyncCommand
    from app.services.ecosystem_commands import RIGHTS
    cmd = await db.get(SyncCommand, command_id)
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
    if body.approve:
        if cmd.type == "crosswalk.link":
            await _crosswalk(db, cmd, user.id)
        elif cmd.type == "supplier_price.propose":
            await _price(db, cmd, user.id)
    cmd.decision, cmd.decided_by, cmd.decided_at = ("approved" if body.approve else "rejected"), user.id, datetime.now(timezone.utc)
    # the decision becomes the stored command_result, so the client's replay of the same idempotency key learns the outcome
    if body.approve:
        res = {"command_id": str(cmd.id), "status": "applied"}
        if cmd.type == "supplier_price.propose" and cmd.target_id:   # the new version arrives in the feed (sequenced after commit)
            res.update(entity="supplier_price", record_id=str(cmd.target_id))
    else:
        res = {"command_id": str(cmd.id), "status": "rejected",
               "error": {"error": "rejected", "code": "forbidden", "retryable": False, "correlation_id": str(cmd.id),
                         "detail": ("Rejected by an ERP reviewer. " + (body.note or "")).strip()[:500]}}
    cmd.result = res
    from app.crud import audit as audit_crud
    await audit_crud.log_event(db, event_type="ECOSYSTEM_PROPOSAL_DECIDED", actor_id=user.id, actor_email=getattr(user, "email", None),
                               target_type="sync_command", target_id=str(cmd.id), target_name=f"{cmd.type} {cmd.decision} {body.note}"[:255])
    await db.commit()
    return _out(cmd)
