"""M52.S01.T017 remediation H1: users and roles are global tables, so who may see or change whom is decided here.

A non-superuser (a company ADMIN with users.* rights) may act only on users whose EVERY company access is in a company where the
actor is ADMIN, and never on a superuser. Role assignment is per company (user_role.company_id; NULL = all companies, reserved for
superusers and backfills). Defining roles is for superusers only (roles.py).
"""
from __future__ import annotations

import uuid
from typing import Iterable

from fastapi import HTTPException
from sqlalchemy import and_, delete, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.company import CompanyUserRole, UserCompanyAccess
from app.models.user import User, user_role


def manageable_clause(actor):
    """SQL condition on User for what `actor` may see/manage; None = unrestricted (superuser)."""
    if getattr(actor, "is_superuser", False):
        return None
    admin_cos = select(UserCompanyAccess.company_id).where(UserCompanyAccess.user_id == actor.id,
                                                           UserCompanyAccess.role == CompanyUserRole.ADMIN)
    outside = select(UserCompanyAccess.user_id).where(UserCompanyAccess.company_id.notin_(admin_cos))
    inside = select(UserCompanyAccess.user_id).where(UserCompanyAccess.company_id.in_(admin_cos))
    return and_(User.id.in_(inside), User.id.notin_(outside), User.is_superuser.is_(False))


async def ensure_manageable(db: AsyncSession, actor, user_id: uuid.UUID) -> None:
    """404 (not 403: do not confirm the user exists) unless the actor may manage that user."""
    cond = manageable_clause(actor)
    if cond is None:
        return
    if (await db.execute(select(User.id).where(User.id == user_id, cond))).first() is None:
        raise HTTPException(404, "User not found")


async def active_company(db: AsyncSession) -> uuid.UUID:
    from app.core.tenant_context import current_company_id
    return current_company_id.get() or (await db.execute(text("SELECT app_default_company_id()"))).scalar()


async def set_company_roles(db: AsyncSession, user_id: uuid.UUID, role_ids: Iterable[uuid.UUID], company_id: uuid.UUID | None = None) -> None:
    """Replace the roles the user holds in ONE company (the active one by default); other companies' assignments are untouched."""
    cid = company_id or await active_company(db)
    ids = list(dict.fromkeys(role_ids))
    await db.execute(delete(user_role).where(user_role.c.user_id == user_id, user_role.c.company_id == cid))
    if ids:
        await db.execute(insert(user_role), [{"user_id": user_id, "role_id": r, "company_id": cid} for r in ids])


async def use_company(db: AsyncSession, company_id: uuid.UUID) -> None:
    """Switch this task and the session's OPEN transaction to `company_id` (sign-in: the user's own default company)."""
    from app.core.tenant_context import bypass_rls, current_company_id
    current_company_id.set(company_id)
    bypass_rls.set(False)
    if db.in_transaction():
        await db.execute(text("SELECT set_config('app.company_id', :c, true), set_config('app.bypass_rls', 'off', true)"), {"c": str(company_id)})


async def default_company_of(db: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    from app.models.company import Company
    row = (await db.execute(select(UserCompanyAccess.company_id).join(Company, Company.id == UserCompanyAccess.company_id)
                            .where(UserCompanyAccess.user_id == user_id, Company.is_active.is_(True))
                            .order_by(UserCompanyAccess.is_default.desc(), UserCompanyAccess.created_at).limit(1))).scalar()
    return row


async def stamp_sign_in(db: AsyncSession, user) -> None:
    """M3: sign-in (and failed sign-in) audit rows of a known user are written in THAT user's default company: audit_logs stays a
    tenant table (each company's administrators see their own people's sign-ins and nobody else's), instead of a global table that every
    reader would have to filter. Unknown user names land in the default company."""
    if user is None:
        return
    cid = await default_company_of(db, user.id)
    if cid is not None:
        await use_company(db, cid)
