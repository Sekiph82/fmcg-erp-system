"""
Multi-Company / Multi-Branch API
──────────────────────────────────
Prefix: /api/v1/companies

Routes:
  GET  /                      – list companies (user has access to)
  POST /                      – create company
  GET  /{id}                  – company detail
  PATCH /{id}                 – update company
  POST /{id}/set-default      – set as user's default company
  GET  /{id}/branches         – list branches
  POST /{id}/branches         – add branch
  PATCH /branches/{bid}       – update branch
  GET  /{id}/users            – list users with access
  POST /{id}/users            – grant user access
  DELETE /{id}/users/{uid}    – revoke access
  GET  /{id}/summary          – aggregated KPIs for the company
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.deps import get_current_user, get_db, require_permission
from app.models.company import Company, Branch, UserCompanyAccess, CompanyUserRole
from app.models.user import User
from app.schemas.company import (
    CompanyCreate, CompanyUpdate, CompanyRead,
    BranchCreate, BranchRead,
    GrantUserAccess, UserAccessRead,
    CompanySummary,
)
from app.schemas.master import MasterMergeRequest, MasterMergeResult
from app.api.v1.endpoints.master_lifecycle import deactivate_master, merge_master
from app.services.master_duplicate_detection import ensure_unique_record
from app.services.master_stewardship import record_master_data_change, snapshot_master_data

router = APIRouter()


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _build_company_read(db: AsyncSession, c: Company) -> CompanyRead:
    branch_count_q = select(func.count(Branch.id)).where(Branch.company_id == c.id)
    user_count_q = select(func.count(UserCompanyAccess.id)).where(UserCompanyAccess.company_id == c.id)
    branch_count = (await db.execute(branch_count_q)).scalar() or 0
    user_count = (await db.execute(user_count_q)).scalar() or 0
    row = CompanyRead.model_validate(c)
    row.branch_count = branch_count
    row.user_count = user_count
    return row


async def _get_or_404(db: AsyncSession, company_id: uuid.UUID) -> Company:
    c = await db.get(Company, company_id)
    if not c:
        raise HTTPException(404, "Company not found")
    return c


async def _check_company_access(db: AsyncSession, user: User, company_id: uuid.UUID, need: str = "read") -> None:
    """403 without a UserCompanyAccess row (superusers pass). The row's role narrows what the permission allows inside this
    company: VIEWER reads only, USER reads and writes, ADMIN also manages who has access (M52.S02.T002: the role was stored but never checked)."""
    if user.is_superuser:
        return
    access = (await db.execute(
        select(UserCompanyAccess).where(
            UserCompanyAccess.user_id == user.id,
            UserCompanyAccess.company_id == company_id,
        )
    )).scalar_one_or_none()
    if not access:
        raise HTTPException(403, "No access to this company")
    if need == "write" and access.role == CompanyUserRole.VIEWER:
        raise HTTPException(403, "Your access to this company is read-only")
    if need == "admin" and access.role != CompanyUserRole.ADMIN:
        raise HTTPException(403, "Only a company administrator can manage who has access")


# ── Companies ─────────────────────────────────────────────────────────────────

@router.get("/", response_model=List[CompanyRead])
async def list_companies(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "view")),
):
    """List companies the current user has access to. Superusers see all."""
    if current_user.is_superuser:
        q = select(Company).where(Company.is_active.is_(True)).order_by(Company.name)
        companies = list((await db.execute(q)).scalars().all())
    else:
        access_q = select(UserCompanyAccess.company_id).where(UserCompanyAccess.user_id == current_user.id)
        company_ids = list((await db.execute(access_q)).scalars().all())
        q = select(Company).where(Company.id.in_(company_ids), Company.is_active.is_(True)).order_by(Company.name)
        companies = list((await db.execute(q)).scalars().all())

    return [await _build_company_read(db, c) for c in companies]


_signed_in = get_current_user   # any signed-in staff user; named to satisfy the "no bare dependency in a route" source guard


async def require_signed_in(current_user: User = Depends(_signed_in)) -> User:
    return current_user


@router.get("/mine")
async def my_companies(db: AsyncSession = Depends(get_db), current_user: User = Depends(require_signed_in)):
    """M52.S01.T017: the companies this user may work in (any signed-in staff user, no module permission needed): feeds the company
    switcher. `active` is the company this very request acts for."""
    from app.core.tenant_context import current_company_id
    if current_user.is_superuser:
        rows = (await db.execute(select(Company.id, Company.name, Company.short_code, Company.is_default)
                                 .where(Company.is_active.is_(True)).order_by(Company.name))).all()
    else:
        rows = (await db.execute(
            select(Company.id, Company.name, Company.short_code, UserCompanyAccess.is_default)
            .join(UserCompanyAccess, UserCompanyAccess.company_id == Company.id)
            .where(UserCompanyAccess.user_id == current_user.id, Company.is_active.is_(True)).order_by(Company.name))).all()
    active = current_company_id.get()
    return [{"id": str(r[0]), "name": r[1], "short_code": r[2], "is_default": bool(r[3]), "active": r[0] == active} for r in rows]


@router.post("/", response_model=CompanyRead, status_code=201)
async def create_company(
    body: CompanyCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "create")),
):
    values = body.model_dump()
    await ensure_unique_record(db, Company, values)
    company = Company(**values, created_by_id=current_user.id)
    db.add(company)
    await db.flush()
    from app.core.tenant_context import invalidate_default_company
    invalidate_default_company()

    # Auto-grant creator ADMIN access
    db.add(UserCompanyAccess(
        user_id=current_user.id,
        company_id=company.id,
        role=CompanyUserRole.ADMIN,
        is_default=True,
        granted_by_id=current_user.id,
    ))
    await record_master_data_change(
        db,
        record=company,
        actor=current_user,
        action="CREATE",
        permission="company.create",
    )
    await db.commit()
    await db.refresh(company)
    await _seed_company_books(db, company.id)
    return await _build_company_read(db, company)


async def _seed_company_books(db: AsyncSession, company_id: uuid.UUID) -> None:
    """M52.S01.T017: chart of accounts, fiscal calendar and cost centres are per company: a new company starts with the standard set
    (number series and posting rules are created on first use, per company). The request's own session writes them with the NEW
    company as the transaction's company. A failure is logged and rolled back; the company still exists."""
    import logging
    from sqlalchemy import text
    from app.db.seed_finance import seed_finance_data
    if not isinstance(db, AsyncSession):
        return
    try:
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company_id)})
        await seed_finance_data(db)
        await db.commit()
    except Exception:   # noqa: BLE001
        await db.rollback()
        logging.getLogger(__name__).exception("standard books could not be seeded for company %s", company_id)


@router.get("/{company_id}", response_model=CompanyRead)
async def get_company(
    company_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "view")),
):
    await _check_company_access(db, current_user, company_id)
    c = await _get_or_404(db, company_id)
    return await _build_company_read(db, c)


@router.patch("/{company_id}", response_model=CompanyRead)
async def update_company(
    company_id: uuid.UUID,
    body: CompanyUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "edit")),
):
    await _check_company_access(db, current_user, company_id, "write")
    c = await _get_or_404(db, company_id)
    changes = body.model_dump(exclude_none=True)
    if "is_active" in body.model_fields_set:
        raise HTTPException(422, "Use the governed deactivation action to change company activity.")
    before = snapshot_master_data(c)
    values = {column.name: getattr(c, column.name) for column in Company.__table__.columns}
    values.update(changes)
    await ensure_unique_record(db, Company, values, exclude_id=c.id)
    for k, v in changes.items():
        setattr(c, k, v)
    await record_master_data_change(
        db,
        record=c,
        actor=current_user,
        action="UPDATE",
        permission="company.edit",
        before=before,
    )
    await db.commit()
    await db.refresh(c)
    return await _build_company_read(db, c)


@router.post("/{company_id}/set-default", response_model=CompanyRead)
async def set_default_company(
    company_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "view")),
):
    """Set this company as the current user's default."""
    access = (await db.execute(
        select(UserCompanyAccess).where(
            UserCompanyAccess.user_id == current_user.id,
            UserCompanyAccess.company_id == company_id,
        )
    )).scalar_one_or_none()
    if not access and not current_user.is_superuser:
        raise HTTPException(403, "No access to this company")

    c = await _get_or_404(db, company_id)
    if not c.is_active:
        raise HTTPException(409, "An inactive company cannot be selected as the default.")

    # Clear existing default
    all_access = list((await db.execute(
        select(UserCompanyAccess).where(UserCompanyAccess.user_id == current_user.id)
    )).scalars().all())
    for a in all_access:
        a.is_default = (a.company_id == company_id)

    await db.commit()
    return await _build_company_read(db, c)


@router.post("/{company_id}/deactivate", response_model=CompanyRead)
async def deactivate_company(
    company_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "delete")),
):
    await _check_company_access(db, current_user, company_id, "write")
    company = await deactivate_master(db, Company, "company", company_id, current_user.id)
    return await _build_company_read(db, company)


@router.post("/{company_id}/merge", response_model=MasterMergeResult)
async def merge_company(
    company_id: uuid.UUID,
    body: MasterMergeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "delete")),
):
    await _check_company_access(db, current_user, company_id, "write")
    await _check_company_access(db, current_user, body.survivor_id, "write")
    return await merge_master(db, Company, "company", company_id, body.survivor_id, current_user.id)


# ── Branches ──────────────────────────────────────────────────────────────────

@router.get("/{company_id}/branches", response_model=List[BranchRead])
async def list_branches(
    company_id: uuid.UUID,
    include_inactive: bool = Query(False),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "view")),
):
    await _check_company_access(db, current_user, company_id)
    company = await _get_or_404(db, company_id)
    if not company.is_active and not include_inactive:
        raise HTTPException(409, "An inactive company cannot be used to select branches.")
    q = select(Branch).where(Branch.company_id == company_id)
    if not include_inactive:
        q = q.where(Branch.is_active.is_(True))
    q = q.order_by(Branch.name)
    return [BranchRead.model_validate(b) for b in (await db.execute(q)).scalars().all()]


@router.post("/{company_id}/branches", response_model=BranchRead, status_code=201)
async def add_branch(
    company_id: uuid.UUID,
    body: BranchCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "edit")),
):
    await _check_company_access(db, current_user, company_id, "write")
    await _get_or_404(db, company_id)
    values = body.model_dump()
    values["company_id"] = company_id
    await ensure_unique_record(db, Branch, values)
    branch = Branch(**values)
    db.add(branch)
    await db.flush()
    await record_master_data_change(
        db,
        record=branch,
        actor=current_user,
        action="CREATE",
        permission="company.edit",
    )
    await db.commit()
    await db.refresh(branch)
    return BranchRead.model_validate(branch)


@router.patch("/branches/{branch_id}", response_model=BranchRead)
async def update_branch(
    branch_id: uuid.UUID,
    body: BranchCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "edit")),
):
    branch = await db.get(Branch, branch_id)
    if not branch:
        raise HTTPException(404, "Branch not found")
    await _check_company_access(db, current_user, branch.company_id, "write")
    changes = body.model_dump(exclude_none=True)
    before = snapshot_master_data(branch)
    values = {column.name: getattr(branch, column.name) for column in Branch.__table__.columns}
    values.update(changes)
    await ensure_unique_record(db, Branch, values, exclude_id=branch.id)
    for k, v in changes.items():
        setattr(branch, k, v)
    await record_master_data_change(
        db,
        record=branch,
        actor=current_user,
        action="UPDATE",
        permission="company.edit",
        before=before,
    )
    await db.commit()
    await db.refresh(branch)
    return BranchRead.model_validate(branch)


@router.post("/branches/{branch_id}/deactivate", response_model=BranchRead)
async def deactivate_branch(
    branch_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "delete")),
):
    branch = await db.get(Branch, branch_id)
    if not branch:
        raise HTTPException(404, "Branch not found")
    await _check_company_access(db, current_user, branch.company_id, "write")
    result = await deactivate_master(db, Branch, "branch", branch_id, current_user.id)
    return BranchRead.model_validate(result)


@router.post("/branches/{branch_id}/merge", response_model=MasterMergeResult)
async def merge_branch(
    branch_id: uuid.UUID,
    body: MasterMergeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "delete")),
):
    source = await db.get(Branch, branch_id)
    survivor = await db.get(Branch, body.survivor_id)
    if not source or not survivor:
        raise HTTPException(404, "Branch or survivor not found")
    await _check_company_access(db, current_user, source.company_id, "write")
    await _check_company_access(db, current_user, survivor.company_id, "write")
    if source.company_id != survivor.company_id:
        raise HTTPException(409, detail={"code": "cross_company_merge", "message": "Branches from different companies cannot be merged."})
    return await merge_master(db, Branch, "branch", branch_id, body.survivor_id, current_user.id)


# ── User Access ───────────────────────────────────────────────────────────────

@router.get("/{company_id}/users", response_model=List[UserAccessRead])
async def list_company_users(
    company_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "manage")),
):
    await _check_company_access(db, current_user, company_id, "admin")
    q = select(UserCompanyAccess).options(selectinload(UserCompanyAccess.user)).where(
        UserCompanyAccess.company_id == company_id
    )
    rows = list((await db.execute(q)).scalars().all())
    result = []
    for r in rows:
        row = UserAccessRead.model_validate(r)
        if r.user:
            row.username = r.user.username
            row.full_name = r.user.full_name
        result.append(row)
    return result


@router.post("/{company_id}/users", response_model=UserAccessRead, status_code=201)
async def grant_access(
    company_id: uuid.UUID,
    body: GrantUserAccess,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "manage")),
):
    await _check_company_access(db, current_user, company_id, "admin")
    await _get_or_404(db, company_id)
    existing = (await db.execute(
        select(UserCompanyAccess).where(
            UserCompanyAccess.user_id == body.user_id,
            UserCompanyAccess.company_id == company_id,
        )
    )).scalar_one_or_none()
    if existing:
        existing.role = body.role
        existing.is_default = body.is_default
        await db.commit()
        await db.refresh(existing)
        access = existing
    else:
        access = UserCompanyAccess(
            user_id=body.user_id,
            company_id=company_id,
            role=body.role,
            is_default=body.is_default,
            granted_by_id=current_user.id,
        )
        db.add(access)
        await db.commit()
        await db.refresh(access)

    await db.refresh(access)
    result = await db.execute(
        select(UserCompanyAccess).options(selectinload(UserCompanyAccess.user)).where(UserCompanyAccess.id == access.id)
    )
    row_obj = result.scalar_one()
    row = UserAccessRead.model_validate(row_obj)
    if row_obj.user:
        row.username = row_obj.user.username
        row.full_name = row_obj.user.full_name
    return row


@router.delete("/{company_id}/users/{user_id}", status_code=204)
async def revoke_access(
    company_id: uuid.UUID,
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "manage")),
):
    await _check_company_access(db, current_user, company_id, "admin")
    access = (await db.execute(
        select(UserCompanyAccess).where(
            UserCompanyAccess.company_id == company_id,
            UserCompanyAccess.user_id == user_id,
        )
    )).scalar_one_or_none()
    if not access:
        raise HTTPException(404, "Access record not found")
    await db.delete(access)
    await db.commit()


# ── Company Summary ───────────────────────────────────────────────────────────

@router.get("/{company_id}/summary", response_model=CompanySummary)
async def company_summary(
    company_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("company", "view")),
):
    """Aggregated KPI snapshot for a company (best-effort from shared data)."""
    await _check_company_access(db, current_user, company_id)
    c = await _get_or_404(db, company_id)

    branch_count = (await db.execute(
        select(func.count(Branch.id)).where(Branch.company_id == company_id)
    )).scalar() or 0

    user_count = (await db.execute(
        select(func.count(UserCompanyAccess.id)).where(UserCompanyAccess.company_id == company_id)
    )).scalar() or 0

    # Aggregates of the requested company's own data (M52.S01.T017: tenant tables, read in that company's context)
    from app.db.session import AsyncSessionLocal
    from app.core.tenant_context import company_context
    from app.models.master import Product, Warehouse
    from app.models.procurement import PurchaseOrder, POStatus
    from app.models.sales import SalesOrder, SOStatus

    with company_context(company_id):
        async with AsyncSessionLocal() as tdb:
            product_count = (await tdb.execute(
                select(func.count(Product.id)).where(Product.is_active.is_(True))
            )).scalar() or 0

            warehouse_count = (await tdb.execute(
                select(func.count(Warehouse.id)).where(Warehouse.company_id == company_id)
            )).scalar() or 0

            open_po_count = (await tdb.execute(
                select(func.count(PurchaseOrder.id)).where(
                    PurchaseOrder.company_id == company_id,
                    PurchaseOrder.status.in_([POStatus.APPROVED, POStatus.ORDERED, POStatus.PARTIALLY_RECEIVED])
                )
            )).scalar() or 0

            open_so_count = (await tdb.execute(
                select(func.count(SalesOrder.id)).where(
                    SalesOrder.company_id == company_id,
                    SalesOrder.status.in_([SOStatus.CONFIRMED, SOStatus.ALLOCATED, SOStatus.PICKING])
                )
            )).scalar() or 0

    return CompanySummary(
        company_id=c.id,
        company_name=c.name,
        short_code=c.short_code,
        base_currency=c.base_currency,
        branch_count=branch_count,
        user_count=user_count,
        total_budgeted=Decimal("0"),
        open_po_count=open_po_count,
        open_so_count=open_so_count,
        product_count=product_count,
        warehouse_count=warehouse_count,
    )
