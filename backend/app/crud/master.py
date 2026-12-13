from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_
from typing import Optional, List
import uuid
from fastapi import HTTPException

from app.models.master import Product, Material, Supplier, Warehouse
from app.models.company import Company, Branch
from app.schemas.master import (
    ProductCreate, ProductUpdate,
    MaterialCreate, MaterialUpdate,
    SupplierCreate, SupplierUpdate,
    WarehouseCreate, WarehouseUpdate,
)
from app.services.master_duplicate_detection import ensure_unique_record


# ── Generic helpers ────────────────────────────────────────────────────────────

async def _get(db, model, id_):
    result = await db.execute(select(model).where(model.id == id_))
    return result.scalar_one_or_none()


async def _list(db, model, skip=0, limit=50, include_inactive=False):
    query = select(model)
    if not include_inactive:
        query = query.where(model.is_active.is_(True))
    # M57.S01.T018 (G30 finding): without ORDER BY, PostgreSQL may return pages in any order (rows repeated or skipped between
    # pages). Business key first, id as the unique tie-breaker.
    key = next((getattr(model, c) for c in ("code", "sku", "name") if hasattr(model, c)), None)
    query = query.order_by(*([key] if key is not None else []), model.id)
    result = await db.execute(query.offset(skip).limit(limit))
    return list(result.scalars().all())


async def _count(db, model):
    result = await db.execute(select(func.count()).select_from(model))
    return result.scalar_one()


# ── Supplier ───────────────────────────────────────────────────────────────────

async def get_supplier(db: AsyncSession, supplier_id: uuid.UUID) -> Optional[Supplier]:
    return await _get(db, Supplier, supplier_id)

async def list_suppliers(db: AsyncSession, skip=0, limit=50, include_inactive=False) -> List[Supplier]:
    return await _list(db, Supplier, skip, limit, include_inactive)

async def create_supplier(db: AsyncSession, data: SupplierCreate) -> Supplier:
    values = data.model_dump()
    await ensure_unique_record(db, Supplier, values)
    obj = Supplier(**values)
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj

async def update_supplier(db: AsyncSession, obj: Supplier, data: SupplierUpdate) -> Supplier:
    changes = data.model_dump(exclude_unset=True)
    values = {column.name: getattr(obj, column.name) for column in Supplier.__table__.columns}
    values.update(changes)
    await ensure_unique_record(db, Supplier, values, exclude_id=obj.id)
    for k, v in changes.items():
        setattr(obj, k, v)
    await db.flush()
    await db.refresh(obj)
    return obj


# ── Product ────────────────────────────────────────────────────────────────────

async def get_product(db: AsyncSession, product_id: uuid.UUID) -> Optional[Product]:
    return await _get(db, Product, product_id)

async def list_products(db: AsyncSession, skip=0, limit=50, include_inactive=False) -> List[Product]:
    return await _list(db, Product, skip, limit, include_inactive)

async def create_product(db: AsyncSession, data: ProductCreate) -> Product:
    values = data.model_dump()
    await ensure_unique_record(db, Product, values)
    obj = Product(**values)
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj

async def update_product(db: AsyncSession, obj: Product, data: ProductUpdate) -> Product:
    changes = data.model_dump(exclude_unset=True)
    values = {column.name: getattr(obj, column.name) for column in Product.__table__.columns}
    values.update(changes)
    await ensure_unique_record(db, Product, values, exclude_id=obj.id)
    for k, v in changes.items():
        setattr(obj, k, v)
    await db.flush()
    await db.refresh(obj)
    return obj


# ── Material ───────────────────────────────────────────────────────────────────

async def get_material(db: AsyncSession, material_id: uuid.UUID) -> Optional[Material]:
    return await _get(db, Material, material_id)

async def list_materials(db: AsyncSession, skip=0, limit=50, include_inactive=False, search: Optional[str] = None) -> List[Material]:
    if not search:
        return await _list(db, Material, skip, limit, include_inactive)
    # the page loads one page of rows: a search over more materials than that must run here, not on the loaded page
    like = f"%{search.strip()}%"
    query = select(Material).where(or_(Material.code.ilike(like), Material.name.ilike(like)))
    if not include_inactive:
        query = query.where(Material.is_active.is_(True))
    result = await db.execute(query.order_by(Material.code, Material.id).offset(skip).limit(limit))
    return list(result.scalars().all())

async def create_material(db: AsyncSession, data: MaterialCreate) -> Material:
    values = data.model_dump()
    await ensure_unique_record(db, Material, values)
    obj = Material(**values)
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj

async def update_material(db: AsyncSession, obj: Material, data: MaterialUpdate) -> Material:
    changes = data.model_dump(exclude_unset=True)
    values = {column.name: getattr(obj, column.name) for column in Material.__table__.columns}
    values.update(changes)
    await ensure_unique_record(db, Material, values, exclude_id=obj.id)
    for k, v in changes.items():
        setattr(obj, k, v)
    await db.flush()
    await db.refresh(obj)
    return obj


# ── Warehouse ──────────────────────────────────────────────────────────────────

async def get_warehouse(db: AsyncSession, warehouse_id: uuid.UUID) -> Optional[Warehouse]:
    return await _get(db, Warehouse, warehouse_id)

async def list_warehouses(db: AsyncSession, skip=0, limit=50, include_inactive=False) -> List[Warehouse]:
    if include_inactive:
        return await _list(db, Warehouse, skip, limit, include_inactive)
    branch_has_active_company = (
        select(Branch.id)
        .join(Company, Company.id == Branch.company_id)
        .where(
            Branch.id == Warehouse.branch_id,
            Branch.is_active.is_(True),
            Company.is_active.is_(True),
        )
        .exists()
    )
    company_has_active_parent = (
        select(Company.id)
        .where(
            Company.id == Warehouse.company_id,
            Company.is_active.is_(True),
        )
        .exists()
    )
    query = select(Warehouse).where(
        Warehouse.is_active.is_(True),
        or_(Warehouse.company_id.is_(None), company_has_active_parent),
        or_(Warehouse.branch_id.is_(None), branch_has_active_company),
    )
    result = await db.execute(query.offset(skip).limit(limit))
    return list(result.scalars().all())

async def create_warehouse(db: AsyncSession, data: WarehouseCreate) -> Warehouse:
    values = data.model_dump()
    await _validate_warehouse_scope(db, values.get("company_id"), values.get("branch_id"))
    await ensure_unique_record(db, Warehouse, values)
    obj = Warehouse(**values)
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj

async def update_warehouse(db: AsyncSession, obj: Warehouse, data: WarehouseUpdate) -> Warehouse:
    changes = data.model_dump(exclude_unset=True)
    values = {column.name: getattr(obj, column.name) for column in Warehouse.__table__.columns}
    values.update(changes)
    await _validate_warehouse_scope(db, values.get("company_id"), values.get("branch_id"))
    await ensure_unique_record(db, Warehouse, values, exclude_id=obj.id)
    for k, v in changes.items():
        setattr(obj, k, v)
    await db.flush()
    await db.refresh(obj)
    return obj


async def _validate_warehouse_scope(db: AsyncSession, company_id, branch_id) -> None:
    """Reject a warehouse whose explicit company conflicts with its branch's owner."""
    if company_id is None or branch_id is None:
        return
    branch_company_id = await db.scalar(
        select(Branch.company_id).where(Branch.id == branch_id)
    )
    if branch_company_id is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "warehouse_branch_not_found",
                "message": "The selected branch does not exist.",
            },
        )
    if branch_company_id != company_id:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "warehouse_branch_company_mismatch",
                "message": "The selected branch does not belong to the selected company.",
            },
        )


# ── Delete helpers ─────────────────────────────────────────────────────────────

async def delete_supplier(db: AsyncSession, obj: Supplier) -> None:
    await db.delete(obj)
    await db.flush()

async def delete_product(db: AsyncSession, obj: Product) -> None:
    await db.delete(obj)
    await db.flush()

async def delete_material(db: AsyncSession, obj: Material) -> None:
    await db.delete(obj)
    await db.flush()

async def delete_warehouse(db: AsyncSession, obj: Warehouse) -> None:
    await db.delete(obj)
    await db.flush()
