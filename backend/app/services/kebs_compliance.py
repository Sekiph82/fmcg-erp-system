"""KEBS permit compliance (M60 INT-097). There is no KEBS API to call, so this tracks the permits the company holds.

* A product listed in kebs_permit_requirements needs a valid KEBS certificate (authority KEBS, entity PRODUCT, entity_id = product id,
  permit_type SM / DM / ISM, not expired). Missing or expired = a gap.
* A gap WARNS on sales-order confirm and label print. Nobody is hard-blocked: a person with quality.approve (the compliance
  manager) can continue with a written reason, and that is written to the audit log.
* Expiry alerts at 90 / 60 / 30 days (and when already expired) go to the compliance managers once per level."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.access_control import has_permission
from app.models.master import Product
from app.models.regulatory_certs import CertAuthority, CertEntityType, CertStatus, KEBSPermitRequirement, RegulatoryCertificate

OVERRIDE_PERMISSION = "quality.approve"
VALID_STATUSES = (CertStatus.ACTIVE, CertStatus.PENDING_RENEWAL)


async def permit_gaps(db: AsyncSession, product_ids: Iterable[uuid.UUID], today: Optional[date] = None) -> List[Dict[str, Any]]:
    """Products among product_ids that need a KEBS permit and have none that is valid today."""
    today = today or date.today()
    ids = list({p for p in product_ids if p})
    if not ids:
        return []
    products = (await db.execute(select(Product).join(KEBSPermitRequirement, KEBSPermitRequirement.product_id == Product.id).where(Product.id.in_(ids)))).scalars().all()
    if not products:
        return []
    certs = (await db.execute(select(RegulatoryCertificate).where(
        RegulatoryCertificate.authority == CertAuthority.KEBS, RegulatoryCertificate.entity_type == CertEntityType.PRODUCT,
        RegulatoryCertificate.entity_id.in_([str(p.id) for p in products]), RegulatoryCertificate.is_active == True))).scalars().all()  # noqa: E712
    by_product: Dict[str, List[RegulatoryCertificate]] = {}
    for c in certs:
        by_product.setdefault(c.entity_id, []).append(c)
    gaps = []
    for p in products:
        mine = by_product.get(str(p.id), [])
        if any(c.status in VALID_STATUSES and (c.expiry_date is None or c.expiry_date >= today) for c in mine):
            continue
        latest = max(mine, key=lambda c: c.expiry_date or date.min, default=None)
        gaps.append({"product_id": str(p.id), "sku": p.sku, "name": p.name, "problem": "EXPIRED" if latest else "MISSING",
                     "cert_ref": latest.cert_ref if latest else None, "permit_no": latest.certificate_number if latest else None,
                     "expired_on": str(latest.expiry_date) if latest and latest.expiry_date else None})
    return gaps


async def enforce_or_override(db: AsyncSession, user: Any, product_ids: Iterable[uuid.UUID], override_reason: Optional[str],
                              doc_type: str, doc_id: str) -> List[Dict[str, Any]]:
    """Warn (409 with the SKUs) when a product has no valid KEBS permit; continue with an audited manager override.
    Returns the gaps that were overridden (empty when everything is covered). Does not commit."""
    gaps = await permit_gaps(db, product_ids)
    if not gaps:
        return []
    reason = (override_reason or "").strip()
    if not reason:
        skus = ", ".join(g["sku"] for g in gaps[:10])
        raise HTTPException(409, detail={"code": "KEBS_PERMIT_WARNING", "message": f"No valid KEBS permit for: {skus}. A compliance manager can continue with a reason.",
                                         "items": gaps})
    if not has_permission(user, OVERRIDE_PERMISSION):
        raise HTTPException(403, "Only a compliance manager can continue without a valid KEBS permit.")
    from app.models.audit_log import AuditLog
    db.add(AuditLog(actor_id=user.id, actor_email=getattr(user, "email", None), actor_name=getattr(user, "full_name", None),
                    event_type="kebs.permit_override", module="quality", target_type=doc_type, target_id=str(doc_id),
                    details={"reason": reason[:500], "products": [{k: g[k] for k in ("sku", "problem", "cert_ref")} for g in gaps]}))
    return gaps


async def compliance_managers(db: AsyncSession) -> List[Any]:
    from app.models.role import Role
    from app.models.user import User
    users = (await db.execute(select(User).where(User.is_active == True).options(  # noqa: E712
        selectinload(User.roles).selectinload(Role.permissions)))).scalars().unique().all()
    holders = [u for u in users if not u.is_superuser and has_permission(u, OVERRIDE_PERMISSION)]
    return holders or [u for u in users if u.is_superuser]


def alert_level(days_left: int) -> Optional[int]:
    return 30 if days_left <= 30 else 60 if days_left <= 60 else 90 if days_left <= 90 else None


async def run_expiry_alerts(db: AsyncSession, today: Optional[date] = None) -> Dict[str, int]:
    """Notify the compliance managers once per level (90/60/30 days, expired counts as 30). Commits."""
    from app.models.notifications import NotificationPriority, NotificationType
    from app.schemas.notifications import NotificationCreate
    from app.services.notifications_service import create_notification
    today = today or date.today()
    certs = (await db.execute(select(RegulatoryCertificate).where(
        RegulatoryCertificate.authority == CertAuthority.KEBS, RegulatoryCertificate.is_active == True,  # noqa: E712
        RegulatoryCertificate.expiry_date.isnot(None), RegulatoryCertificate.status.in_(VALID_STATUSES)))).scalars().all()
    managers = None
    sent = 0
    for c in certs:
        days = (c.expiry_date - today).days
        level = alert_level(days)
        flag = {30: "alert_sent_30d", 60: "alert_sent_60d", 90: "alert_sent_90d"}.get(level)
        if flag is None or getattr(c, flag):
            continue
        managers = managers if managers is not None else await compliance_managers(db)
        what = "expired" if days < 0 else f"expires in {days} days"
        for m in managers:
            await create_notification(db, NotificationCreate(
                user_id=str(m.id), user_name=getattr(m, "full_name", None), title=f"KEBS permit {c.certificate_number or c.cert_ref} {what}",
                message=f"{c.entity_name} ({c.permit_type or 'KEBS'} permit {c.certificate_number or c.cert_ref}) {what} on {c.expiry_date}. Renew it before it lapses.",
                notification_type=NotificationType.WARNING if days >= 0 else NotificationType.ERROR,
                priority=NotificationPriority.HIGH if days <= 30 else NotificationPriority.NORMAL,
                reference_type="regulatory_certificate", reference_id=str(c.id), module="quality"))
        for lvl, name in ((30, "alert_sent_30d"), (60, "alert_sent_60d"), (90, "alert_sent_90d")):
            if lvl >= level:        # a closer alert also covers the wider ones
                setattr(c, name, True)
        sent += 1
    await db.commit()
    return {"certificates_alerted": sent}
