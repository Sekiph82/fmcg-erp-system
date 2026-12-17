"""M57.S03.T002 command API for the FormuLab/PackLab servers (contract `command` -> `command_result`).

POST /api/v1/sync/commands, service account scope commands.write, own company only.
1. The payload must be a valid contract `command` (422 validation_failed) for the account's company (403 forbidden).
2. Idempotency per company and key: same key + same canonical payload = the stored result again; same key + different payload =
   409 idempotency_conflict. Every outcome (applied, pending_approval, rejected) is stored, so a replay never runs twice.
3. Re-authorization on receipt (queued offline commands too): issued_by.user_id is an IdP subject linked to an active ERP user who
   holds the type's ERP right now (stock -> inventory.create/edit, imports -> recipe.create / quality.create, proposals ->
   procurement.create / bom.create / products.edit); otherwise rejected forbidden. The service account alone never authorizes.
4. expected_version (required with target.id): compared with the record's change-feed version; stale -> 409 version_conflict with
   current_version.
5. Stock only through movement, count and correction commands (products; ERP ledger rules apply: no negative stock, reversal
   rules). Imports reuse the S03.T005/T006 import paths (DRAFT). Proposals (supplier_price.propose, bom.propose_draft,
   crosswalk.link) are queued as pending_approval for ERP staff: a command never changes master data or releases anything itself.
   Contract 1.3.0 (quality.create): packaging_spec.qc_result stores PackLab measurements of a released spec with the ERP's own
   pass/fail verdict against the released tolerances (spec status and first article untouched); packaging_spec.revision_evidence
   is source evidence written to the audit log (ECOSYSTEM_SOURCE_EVIDENCE), never an ERP approval.
6. Dead letter: an unexpected failure is stored as rejected internal_error (retryable) and recorded in the reliability console.
"""
from __future__ import annotations

import json
import uuid
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.ecosystem_contract import canonical_sha256, validate

RIGHTS = {"stock.movement": "inventory.create", "stock.count": "inventory.edit", "stock.correction": "inventory.edit",
          "recipe.import_formula_release": "recipe.create", "packaging_spec.import_release": "quality.create",
          "supplier_price.propose": "procurement.create", "bom.propose_draft": "bom.create", "crosswalk.link": "products.edit",
          "packaging_spec.qc_result": "quality.create", "packaging_spec.revision_evidence": "quality.create",
          "formula_release.stability_result": "quality.create"}
PROPOSALS = {"supplier_price.propose", "bom.propose_draft", "crosswalk.link"}
PACKAGING_EVIDENCE = {"packaging_spec.qc_result": "packaging_qc_result_payload",
                      "packaging_spec.revision_evidence": "packaging_revision_evidence_payload"}


class CommandError(Exception):
    def __init__(self, status: int, code: str, detail: str, retryable: bool = False, current_version: int | None = None):
        super().__init__(detail)
        self.status, self.code, self.detail, self.retryable, self.current_version = status, code, detail, retryable, current_version

    def envelope(self, correlation_id: str) -> dict:
        out = {"error": self.detail, "code": self.code, "detail": self.detail, "retryable": self.retryable,
               "correlation_id": correlation_id}
        if self.current_version is not None:
            out["current_version"] = self.current_version
        return out


def _refusal(exc: HTTPException) -> str:
    d = exc.detail
    if isinstance(d, dict):
        return str(d.get("message") or d.get("detail") or d.get("error") or d)
    return str(d)


async def _actor_user(db: AsyncSession, subject: str):
    """The active ERP user behind the IdP subject, with roles loaded for the permission check (None if not linked)."""
    from sqlalchemy.orm import selectinload

    from app.models.ecosystem_identity import IdentityLink
    from app.models.role import Role
    from app.models.user import User
    from app.services.ecosystem_identity import _issuer
    link = (await db.execute(select(IdentityLink).where(IdentityLink.issuer == await _issuer(db),
                                                        IdentityLink.subject == subject))).scalar_one_or_none()
    if link is None:
        return None
    user = (await db.execute(select(User).where(User.id == link.user_id)
                             .options(selectinload(User.roles).selectinload(Role.permissions),
                                      selectinload(User.access_scopes)))).scalar_one_or_none()
    return user if user is not None and user.is_active else None


async def current_version(db: AsyncSession, company_id, record_id) -> int:
    return (await db.execute(text("SELECT COALESCE(max(version), 0) FROM sync_change_events WHERE company_id = :c AND record_id = :r "
                                  "AND sequence IS NOT NULL"), {"c": company_id, "r": record_id})).scalar()


MATERIAL_REASONS = {"TRANSFER", "SCRAP", "SAMPLE_DRAW", "LAB_SAMPLE", "LAB_TRIAL", "STABILITY"}
MATERIAL_REFUSAL = ("Raw materials (materials) accept only stock.count, an in-warehouse transfer, scrap or a sample draw "
                    "(reason_code TRANSFER, SCRAP, SAMPLE_DRAW, LAB_SAMPLE, LAB_TRIAL, STABILITY); goods receipt and production "
                    "consumption stay ERP processes.")


async def _stock(db: AsyncSession, cmd: dict, user, service_company) -> dict:
    """stock.movement / stock.count / stock.correction on the ERP ledger.

    Products: a movement in/out is booked at once; a count, or a movement with reason_code TRANSFER/SCRAP/SAMPLE_DRAW/LAB_*, becomes a
    pending adjustment that the responsible manager approves (M60 D2-D4). Raw materials: only count, in-warehouse transfer, scrap
    and sample draw, always with a lot, always pending approval."""
    from app.models.inventory import Stock, StockMovement, StockType
    from app.models.master import Material, Product, Warehouse
    from app.schemas.inventory import StockEntryRequest, StockIssueRequest
    from app.services import ecosystem_stock as es
    from app.services import inventory_service as inv
    from app.services import stock_adjustments as sa
    user_id = user.id
    p = cmd["payload"]
    try:
        validate("stock_movement_payload", p)
    except HTTPException as exc:
        raise CommandError(422, "validation_failed", "The stock payload does not match the integration contract.") from exc
    ref = f"CMD-{cmd['command_id'][:8]}"
    if cmd["type"] == "stock.correction":
        if not p.get("reverses_movement_id"):
            raise CommandError(422, "validation_failed", "A correction names the movement it reverses (reverses_movement_id).")
        orig = await db.get(StockMovement, uuid.UUID(p["reverses_movement_id"]))
        if orig is not None and orig.stock_type == StockType.MATERIAL:
            raise CommandError(422, "validation_failed", MATERIAL_REFUSAL)
        mv = await inv.reverse_movement_record(db, uuid.UUID(p["reverses_movement_id"]), user_id)
        return {"entity": "stock_balance", "record_id": str(mv.id)}
    wh = await db.get(Warehouse, uuid.UUID(p["warehouse"]["id"]))
    if wh is None or wh.code != p["warehouse"]["code"]:
        raise CommandError(422, "validation_failed", "Unknown warehouse (ERP id and code must both match).")
    item_id = uuid.UUID(p["item"]["id"])
    item, kind = await db.get(Product, item_id), "product"
    if item is not None and item.sku != p["item"]["code"]:
        item = None
    if item is None:
        item, kind = await db.get(Material, item_id), "material"
        if item is not None and item.code != p["item"]["code"]:
            item = None
    if item is None:
        raise CommandError(422, "validation_failed", "Unknown item (ERP id and code must both match a product SKU or material code).")
    reason_code = p.get("reason_code") or ("COUNT" if cmd["type"] == "stock.count" else None)
    if cmd["type"] == "stock.count" and reason_code != "COUNT":
        raise CommandError(422, "validation_failed", "A stock.count carries reason_code COUNT (or none).")
    if cmd["type"] == "stock.movement" and reason_code == "COUNT":
        raise CommandError(422, "validation_failed", "A count is sent as stock.count.")
    if kind == "material" and reason_code not in ({"COUNT"} | MATERIAL_REASONS):
        raise CommandError(422, "validation_failed", MATERIAL_REFUSAL)
    if kind == "material" and p.get("direction") == "in":
        raise CommandError(422, "validation_failed", MATERIAL_REFUSAL)
    qty = es.to_erp_unit(p["quantity"]["value"], p["quantity"]["unit"], item.uom)     # INT-015: unit_mismatch unless convertible
    loc = await es.resolve_location(db, wh.id, p.get("location_code"))                  # INT-016: unknown bin -> 422
    loc_id = loc.id if loc else None
    pending = reason_code is not None            # count, transfer, scrap, sample: waits for the responsible manager
    if pending:
        to_loc = await es.resolve_location(db, wh.id, p.get("to_location_code"))
        lot = await es.resolve_lot(db, kind, item.id, p.get("lot_no"))                  # materials: lot mandatory (below)
        if kind == "material" and lot is None:
            raise CommandError(422, "validation_failed", "A lot is mandatory on every raw-material movement (lot_no).")
        try:
            adj = await sa.request(db, reason_code=reason_code, item_kind=kind, item=item, warehouse=wh, location=loc, to_location=to_loc,
                                   lot=lot, quantity=qty, reason=p["reason"], reference=p.get("reference"), user=user,
                                   source="command", command_id=uuid.UUID(cmd["command_id"]))
        except HTTPException as exc:
            raise CommandError(422, "validation_failed", _refusal(exc)) from exc
        if adj is None:                                                                 # counted = book: nothing to approve
            return {"entity": "stock_balance"}
        return {"status": "pending_approval", "approval_request_id": str(adj.id)}
    if p.get("direction") not in ("in", "out"):
        raise CommandError(422, "validation_failed", "A stock movement needs direction in or out.")
    lot = await es.resolve_lot(db, "product", item.id, p.get("lot_no"), create=p["direction"] == "in")
    req = dict(product_id=item.id, warehouse_id=wh.id, quantity=qty, lot_number=p.get("lot_no"), reference=ref, notes=p["reason"],
               location_id=loc_id, idempotency_key=es.stock_ref(str(service_company), cmd["idempotency_key"]))
    mv = await (inv.stock_entry(db, StockEntryRequest(**req), user_id) if p["direction"] == "in"
                else inv.stock_issue(db, StockIssueRequest(**req), user_id))
    return {"entity": "stock_balance", "record_id": str(mv.id)}


async def _qc_result(db: AsyncSession, p: dict, service, user_id) -> str:
    """packaging_spec.qc_result: the ERP verdict against the released tolerances; the spec itself is not touched."""
    from datetime import datetime

    from app.models.ecosystem_packaging import PackagingQcResult, PackagingSpec
    from app.services.formula_import import _err
    from app.services.packaging_import import _in_tolerance
    spec = (await db.execute(select(PackagingSpec).where(PackagingSpec.release_id == uuid.UUID(p["release_id"]),
                                                         text("company_id = :c").bindparams(c=service.company_id)))
            ).scalar_one_or_none()
    if spec is None:
        raise _err(422, "unknown_release", "No ERP packaging specification exists for this release id.")
    if p["content_sha256"] != spec.content_sha256:
        raise _err(409, "digest_mismatch", "The QC result names another content digest than the released specification.")
    dims = {d["name"]: d for d in spec.dimensions}
    if any(m["name"] not in dims for m in p["measurements"]):
        raise _err(422, "unknown_dimension", "A QC measurement names a dimension the released specification does not have.")
    digest = canonical_sha256(p)
    prior = (await db.execute(select(PackagingQcResult).where(PackagingQcResult.spec_id == spec.id,
                                                              PackagingQcResult.inspection_id == p["inspection_id"]))
             ).scalar_one_or_none()
    if prior is not None:
        if prior.payload_sha256 != digest:
            raise _err(409, "inspection_conflict", "This inspection id was already recorded with different content.")
        return str(prior.id)
    results = []
    for m in p["measurements"]:
        dim = dims[m["name"]]
        in_tol = m["unit"] == dim["nominal"]["unit"] and _in_tolerance(dim, Decimal(m["value"]))
        verified = m["scale_state"] == "metric_verified"
        results.append({"name": m["name"], "value": m["value"], "unit": m["unit"], "nominal": dim["nominal"],
                        "in_tolerance": in_tol, "metric_verified": verified, "pass": in_tol and verified})
    row = PackagingQcResult(spec_id=spec.id, inspection_id=p["inspection_id"],
                            inspected_at=datetime.fromisoformat(p["inspected_at"].replace("Z", "+00:00")),
                            inspector_user_id=user_id, payload_sha256=digest, measurements=p["measurements"], results=results,
                            verdict="pass" if all(r["pass"] for r in results) else "fail")
    db.add(row)
    await db.flush()
    return str(row.id)


async def _revision_evidence(db: AsyncSession, p: dict, user_id) -> None:
    """packaging_spec.revision_evidence: PackLab source evidence in the ERP audit log; never an ERP approval."""
    from app.crud.audit import log_event
    actor = await _actor_user(db, p["actor"]["user_id"])
    await log_event(db, event_type="ECOSYSTEM_SOURCE_EVIDENCE", actor_id=user_id, module="quality", target_type="packaging_revision",
                    target_id=p.get("release_id"), target_name=f"{p['event']} {p['revision_id']}"[:255],
                    details={"source_event_id": p["source_event_id"], "event": p["event"], "revision_id": p["revision_id"],
                             "asset_id": p.get("asset_id"),
                             "release_id": p.get("release_id"), "actor_sub": p["actor"]["user_id"],
                             "actor_display_name": p["actor"]["display_name"], "occurred_at": p["occurred_at"],
                             "content_sha256": p.get("content_sha256"), "reason": p.get("reason"),
                             "actor_linked_erp_user": actor is not None})


async def _apply(db: AsyncSession, cmd: dict, service, user) -> dict:
    user_id = user.id
    t = cmd["type"]
    if t in PROPOSALS:
        if t == "bom.propose_draft":     # M60 (PackLab ask): refuse at once what no approver could approve, with the contract code
            from app.services.ecosystem_bom import CONTRACT_CODES, check_draft
            try:
                await check_draft(db, cmd["payload"])
            except HTTPException as exc:
                d = exc.detail if isinstance(exc.detail, dict) else {}
                raise CommandError(exc.status_code, CONTRACT_CODES.get(d.get("code"), "validation_failed"),
                                   d.get("message") or str(exc.detail)) from exc
        return {"status": "pending_approval", "approval_request_id": cmd["command_id"]}
    if t.startswith("stock."):
        out = await _stock(db, cmd, user, service.company_id)
        return {"status": "applied", **out} if "status" not in out else out
    if t in PACKAGING_EVIDENCE:
        p = cmd["payload"]
        try:
            validate(PACKAGING_EVIDENCE[t], p)
        except HTTPException as exc:
            raise CommandError(422, "validation_failed", "The packaging payload does not match the integration contract.") from exc
        if t == "packaging_spec.qc_result":
            return {"status": "applied", "entity": "packaging_qc_result", "record_id": await _qc_result(db, p, service, user_id)}
        await _revision_evidence(db, p, user_id)
        return {"status": "applied"}
    if t == "formula_release.stability_result":   # M60 (INT-121): reviewed stability study of an imported release
        from app.services.formula_chain_service import apply_stability_result
        return {"status": "applied", "entity": "formula_release", "record_id": await apply_stability_result(db, cmd["payload"], service, user_id)}
    if t == "recipe.import_formula_release":
        from app.services.formula_import import import_release
        out, _ = await import_release(db, cmd["payload"], service)
        return {"status": "applied", "entity": "recipe", "record_id": out["recipe_id"]}
    from app.services.packaging_import import import_release
    validate("packaging_spec_import_release_payload", cmd["payload"])   # contract 1.2.0+: {"release": packaging_spec_release}
    out, _ = await import_release(db, cmd["payload"]["release"], service)
    return {"status": "applied", "entity": "packaging_spec_release", "record_id": out["id"]}


async def _claim(db: AsyncSession, doc: dict, digest: str, service) -> bool:
    """Atomic idempotency claim (INT-014): INSERT ... ON CONFLICT DO NOTHING on (company_id, idempotency_key). A concurrent duplicate
    waits for the winner's transaction, then sees the stored result (replay) - or, if the winner released its claim (retryable
    failure) or rolled back, claims and runs itself."""
    got = await db.execute(text(
        "INSERT INTO sync_commands (id, company_id, idempotency_key, payload_sha256, type, status, service_account_id, "
        "issued_by_subject, payload, result, expected_version, payload_digest) VALUES (:i, :c, :k, :h, :t, 'processing', :sa, :by, "
        "CAST(:p AS jsonb), '{}'::jsonb, :ev, :pd) "
        # R029: no conflict target, so a clash on the command id primary key (a concurrent duplicate racing the arbiter check,
        # or a reused command id) is a claim miss too, not an unhandled unique violation
        "ON CONFLICT DO NOTHING RETURNING id"),
        {"i": doc["command_id"], "c": service.company_id, "k": doc["idempotency_key"], "h": digest, "t": doc["type"],
         "sa": service.id, "by": doc["issued_by"]["user_id"], "p": json.dumps(doc["payload"]), "ev": doc.get("expected_version"),
         "pd": canonical_sha256(doc["payload"])})
    return got.first() is not None


async def handle(db: AsyncSession, doc: dict, service) -> tuple[dict, bool]:
    """(command_result, replayed). Raises CommandError for refusals before acceptance (nothing stored)."""
    from app.core.access_control import has_permission
    from app.models.ecosystem_sync import SyncCommand
    try:
        validate("command", doc)
    except HTTPException as exc:
        raise CommandError(422, "validation_failed", "The command does not match the integration contract.") from exc
    if uuid.UUID(doc["company_id"]) != service.company_id:
        raise CommandError(403, "forbidden", "The command names another company than this service account.")
    digest = canonical_sha256({k: v for k, v in doc.items() if k != "issued_at"})
    for _ in range(3):
        if await _claim(db, doc, digest, service):
            break
        prior = (await db.execute(select(SyncCommand).where(SyncCommand.idempotency_key == doc["idempotency_key"],
                                                            text("company_id = :c").bindparams(c=service.company_id)))
                 ).scalar_one_or_none()
        if prior is None:
            # the holder released its claim (retryable failure) - claim again - or the command id is taken under another key
            continue
        if prior.payload_sha256 != digest:
            raise CommandError(409, "idempotency_conflict", "This idempotency key was already used with a different command.")
        return prior.result, True
    else:
        raise CommandError(409, "idempotency_conflict", "This command id was already used with a different idempotency key.")
    target = doc.get("target") or {}
    if target.get("id"):
        # INT-013: number every committed change first (same mechanism and advisory lock as the feed read), so a change the
        # client has not read yet is still seen by the version check
        from app.services.ecosystem_feed import lock_target, sequence_pending
        await lock_target(db, service.company_id, uuid.UUID(target["id"]), target.get("entity"))   # INT-R007: no change between check and apply
        await sequence_pending(db, service.company_id)
        have = await current_version(db, service.company_id, uuid.UUID(target["id"]))
        if have != doc["expected_version"]:
            raise CommandError(409, "version_conflict", "The record changed since the client read it.", current_version=have)

    result = {"command_id": doc["command_id"]}
    user = await _actor_user(db, doc["issued_by"]["user_id"])
    try:
        if user is None:
            raise CommandError(403, "forbidden", "The issuing person is not an IdP identity linked to an active ERP user.")
        if not has_permission(user, RIGHTS[doc["type"]]):
            raise CommandError(403, "forbidden", f"The issuing person lacks the ERP right {RIGHTS[doc['type']]}.")
        async with db.begin_nested():
            result.update(await _apply(db, doc, service, user))
    except CommandError as exc:
        result.update(status="rejected", error=exc.envelope(doc["command_id"]))
    except HTTPException as exc:      # an ERP rule refused it (stock below zero, reversal rule, import refusal, ...)
        code = "version_conflict" if exc.status_code == 409 else "forbidden" if exc.status_code == 403 else "validation_failed"
        result.update(status="rejected", error=CommandError(exc.status_code, code, _refusal(exc)).envelope(doc["command_id"]))
    except Exception as exc:          # dead letter: stored, retryable, visible in the reliability console
        from app.services import reliability_service as rel
        result.update(status="rejected", error=CommandError(500, "internal_error", "The command could not be applied.",
                                                            retryable=True).envelope(doc["command_id"]))
        await rel.record_isolated("ecosystem_command", f"cmd:{doc['command_id']}", kind="FAILED", provider=service.app,
                                  reference_type="sync_command", reference_id=doc["command_id"], error=str(exc)[:500],
                                  error_code="internal_error")
    validate("command_result", result)
    if (result.get("error") or {}).get("retryable"):
        # INT-014/021: a retryable failure (internal error, timeout, lock conflict) is not a final result: release the claim so
        # a resend of the same key runs the command again
        await db.execute(text("DELETE FROM sync_commands WHERE id = :i"), {"i": doc["command_id"]})
        return result, False
    await db.execute(text("UPDATE sync_commands SET status = :s, result = CAST(:r AS jsonb), "
                          "target_id = CAST(:t AS uuid) WHERE id = :i"),
                     {"s": result["status"], "r": json.dumps(result), "t": target.get("id"), "i": doc["command_id"]})
    await db.flush()
    return result, False
