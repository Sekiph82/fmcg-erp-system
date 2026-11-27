from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_
from sqlalchemy.orm import selectinload
from typing import Optional, List
import uuid

from app.models.user import User
from app.models.role import Role
from app.schemas.user import UserCreate, UserUpdate
from app.core.security import hash_password


async def get_user(db: AsyncSession, user_id: uuid.UUID) -> Optional[User]:
    result = await db.execute(
        select(User)
        .options(selectinload(User.roles).selectinload(Role.permissions))
        .where(User.id == user_id)
    )
    return result.scalar_one_or_none()


async def get_user_by_email(db: AsyncSession, email: str) -> Optional[User]:
    result = await db.execute(select(User).where(User.email == email))
    return result.scalar_one_or_none()


async def get_user_by_username(db: AsyncSession, username: str) -> Optional[User]:
    result = await db.execute(select(User).where(User.username == username))
    return result.scalar_one_or_none()


def _restrict(q, actor):
    from app.services.company_users import manageable_clause
    cond = manageable_clause(actor) if actor is not None else None
    return q if cond is None else q.where(cond)


async def list_users(
    db: AsyncSession,
    *,
    skip: int = 0,
    limit: int = 50,
    search: Optional[str] = None,
    is_active: Optional[bool] = None,
    role_id: Optional[uuid.UUID] = None,
    actor=None,
) -> List[User]:
    q = (
        select(User)
        .options(selectinload(User.roles).selectinload(Role.permissions))
        .distinct()
    )
    if search:
        pattern = f"%{search}%"
        q = q.where(
            or_(
                User.full_name.ilike(pattern),
                User.email.ilike(pattern),
                User.username.ilike(pattern),
            )
        )
    if is_active is not None:
        q = q.where(User.is_active == is_active)
    if role_id:
        q = q.join(User.roles).where(Role.id == role_id)
    q = _restrict(q, actor)
    result = await db.execute(q.order_by(User.username).offset(skip).limit(limit))
    return list(result.scalars().all())


async def count_users(
    db: AsyncSession,
    *,
    search: Optional[str] = None,
    is_active: Optional[bool] = None,
    role_id: Optional[uuid.UUID] = None,
    actor=None,
) -> int:
    q = select(func.count(User.id.distinct()))
    if search:
        pattern = f"%{search}%"
        q = q.where(
            or_(
                User.full_name.ilike(pattern),
                User.email.ilike(pattern),
                User.username.ilike(pattern),
            )
        )
    if is_active is not None:
        q = q.where(User.is_active == is_active)
    if role_id:
        q = q.select_from(User).join(User.roles).where(Role.id == role_id)
    q = _restrict(q, actor)
    result = await db.execute(q)
    return result.scalar_one()


async def create_user(db: AsyncSession, data: UserCreate, *, actor=None) -> User:
    if data.is_superuser and actor is not None and not getattr(actor, "is_superuser", False):
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Only a superuser can create a superuser.")
    user = User(
        email=data.email,
        username=data.username,
        full_name=data.full_name,
        hashed_password=hash_password(data.password),
        is_active=data.is_active,
        is_superuser=data.is_superuser,
    )
    db.add(user)
    await db.flush()
    await db.refresh(user)
    # M52.S01.T017: a new user may work in the company of the person who created them (more grants: Companies > Users)
    from sqlalchemy import text
    from app.core.tenant_context import current_company_id
    from app.models.company import CompanyUserRole, UserCompanyAccess
    cid = current_company_id.get() or (await db.execute(text("SELECT app_default_company_id()"))).scalar()
    if cid:
        db.add(UserCompanyAccess(user_id=user.id, company_id=cid, role=CompanyUserRole.USER, is_default=True))
        await db.flush()
    await db.refresh(user, attribute_names=["roles"])   # the response lists roles: load them now (no lazy IO while serialising)
    return user


async def update_user(db: AsyncSession, user: User, data: UserUpdate) -> User:
    update_data = data.model_dump(exclude_unset=True)
    update_data.pop("is_superuser", None)   # never settable through an update (superusers are made by a superuser through create / a script)
    if "password" in update_data:
        user.hashed_password = hash_password(update_data.pop("password"))
    if "role_ids" in update_data:
        role_ids = update_data.pop("role_ids")
        from app.services.company_users import set_company_roles
        await set_company_roles(db, user.id, role_ids)   # per company: the active one
    for key, value in update_data.items():
        setattr(user, key, value)
    await db.flush()
    await db.refresh(user)
    return user


async def set_user_roles(db: AsyncSession, user: User, role_ids: List[uuid.UUID]) -> User:
    from app.services.company_users import set_company_roles
    await set_company_roles(db, user.id, role_ids)   # M52.S01.T017: roles are per company: the active one
    await db.flush()
    await db.refresh(user, attribute_names=["roles"])
    return user


async def reset_password(db: AsyncSession, user: User, new_password: str) -> None:
    user.hashed_password = hash_password(new_password)
    user.must_change_password = False
    await db.flush()


async def authenticate(db: AsyncSession, username: str, password: str) -> Optional[User]:
    from app.core.security import verify_password
    user = await get_user_by_username(db, username)
    if not user or not verify_password(password, user.hashed_password):
        return None
    return user
