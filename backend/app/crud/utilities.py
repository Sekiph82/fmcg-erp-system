from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional, List
import uuid

from app.models.utilities import SystemConfig, UomConversion, NumberSeries, Currency
from app.schemas.utilities import (
    SystemConfigCreate, SystemConfigUpdate,
    UomConversionCreate, UomConversionUpdate,
    NumberSeriesCreate, NumberSeriesUpdate,
    CurrencyCreate, CurrencyUpdate,
)


# ── SystemConfig ───────────────────────────────────────────────────────────────

RESERVED_KEYS = ("web_push.vapid",)   # platform rows (company_id NULL, written by app_platform_config_put): not creatable / listable per company

async def list_configs(db: AsyncSession, category: Optional[str] = None, skip=0, limit=100) -> List[SystemConfig]:
    q = select(SystemConfig).where(~SystemConfig.key.like("provider_credentials.%"), SystemConfig.key.notin_(RESERVED_KEYS))  # encrypted keys: own screen only
    if category:
        q = q.where(SystemConfig.category == category)
    result = await db.execute(q.order_by(SystemConfig.category, SystemConfig.key).offset(skip).limit(limit))
    return list(result.scalars().all())


async def get_config(db: AsyncSession, config_id: uuid.UUID) -> Optional[SystemConfig]:
    result = await db.execute(select(SystemConfig).where(SystemConfig.id == config_id, SystemConfig.key.notin_(RESERVED_KEYS),
                                                         ~SystemConfig.key.like("provider_credentials.%")))
    return result.scalar_one_or_none()


async def get_config_by_key(db: AsyncSession, key: str) -> Optional[SystemConfig]:
    result = await db.execute(select(SystemConfig).where(SystemConfig.key == key))
    return result.scalar_one_or_none()


async def create_config(db: AsyncSession, data: SystemConfigCreate, user_id: Optional[uuid.UUID] = None) -> SystemConfig:
    obj = SystemConfig(**data.model_dump(), updated_by_id=user_id)
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj


async def update_config(db: AsyncSession, obj: SystemConfig, data: SystemConfigUpdate, user_id: Optional[uuid.UUID] = None) -> SystemConfig:
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(obj, k, v)
    obj.updated_by_id = user_id
    await db.flush()
    await db.refresh(obj)
    return obj


async def delete_config(db: AsyncSession, obj: SystemConfig) -> None:
    await db.delete(obj)
    await db.flush()


# ── UomConversion ──────────────────────────────────────────────────────────────

async def list_conversions(db: AsyncSession, skip=0, limit=100) -> List[UomConversion]:
    result = await db.execute(select(UomConversion).order_by(UomConversion.from_uom, UomConversion.to_uom).offset(skip).limit(limit))
    return list(result.scalars().all())


async def get_conversion(db: AsyncSession, conversion_id: uuid.UUID) -> Optional[UomConversion]:
    result = await db.execute(select(UomConversion).where(UomConversion.id == conversion_id))
    return result.scalar_one_or_none()


async def get_conversion_pair(db: AsyncSession, from_uom: str, to_uom: str) -> Optional[UomConversion]:
    result = await db.execute(
        select(UomConversion).where(UomConversion.from_uom == from_uom, UomConversion.to_uom == to_uom)
    )
    return result.scalar_one_or_none()


async def create_conversion(db: AsyncSession, data: UomConversionCreate, user_id: Optional[uuid.UUID] = None) -> UomConversion:
    obj = UomConversion(**data.model_dump(), created_by_id=user_id)
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj


async def update_conversion(db: AsyncSession, obj: UomConversion, data: UomConversionUpdate) -> UomConversion:
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(obj, k, v)
    await db.flush()
    await db.refresh(obj)
    return obj


async def delete_conversion(db: AsyncSession, obj: UomConversion) -> None:
    await db.delete(obj)
    await db.flush()


# ── NumberSeries ───────────────────────────────────────────────────────────────

async def list_series(db: AsyncSession, skip=0, limit=100) -> List[NumberSeries]:
    result = await db.execute(select(NumberSeries).order_by(NumberSeries.module).offset(skip).limit(limit))
    return list(result.scalars().all())


async def get_series(db: AsyncSession, series_id: uuid.UUID) -> Optional[NumberSeries]:
    result = await db.execute(select(NumberSeries).where(NumberSeries.id == series_id))
    return result.scalar_one_or_none()


async def get_series_by_module(db: AsyncSession, module: str) -> Optional[NumberSeries]:
    result = await db.execute(select(NumberSeries).where(NumberSeries.module == module))
    return result.scalar_one_or_none()


async def create_series(db: AsyncSession, data: NumberSeriesCreate) -> NumberSeries:
    obj = NumberSeries(**data.model_dump())
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj


async def update_series(db: AsyncSession, obj: NumberSeries, data: NumberSeriesUpdate) -> NumberSeries:
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(obj, k, v)
    await db.flush()
    await db.refresh(obj)
    return obj


async def delete_series(db: AsyncSession, obj: NumberSeries) -> None:
    await db.delete(obj)
    await db.flush()


# ── Currency ───────────────────────────────────────────────────────────────────

async def list_currencies(db: AsyncSession, skip=0, limit=100) -> List[Currency]:
    result = await db.execute(select(Currency).order_by(Currency.code).offset(skip).limit(limit))
    return list(result.scalars().all())


async def get_currency(db: AsyncSession, currency_id: uuid.UUID) -> Optional[Currency]:
    result = await db.execute(select(Currency).where(Currency.id == currency_id))
    return result.scalar_one_or_none()


async def get_currency_by_code(db: AsyncSession, code: str) -> Optional[Currency]:
    result = await db.execute(select(Currency).where(Currency.code == code.upper()))
    return result.scalar_one_or_none()


async def get_base_currency(db: AsyncSession) -> Optional[Currency]:
    result = await db.execute(select(Currency).where(Currency.is_base == True))  # noqa: E712
    return result.scalar_one_or_none()


async def record_registry_rate(db: AsyncSession, obj: Currency, rate) -> None:
    """M57.S01.T015: the registry has no rate store of its own; a rate typed here is today's MANUAL rate in exchange_rates."""
    from datetime import date
    from decimal import Decimal

    from app.models.finance import ExchangeRate, RateSource
    code = obj.code.upper()
    if obj.is_base or code == "KES" or rate is None or Decimal(str(rate)) in (0, 1):
        return
    row = (await db.execute(select(ExchangeRate).where(ExchangeRate.currency == code,
                                                       ExchangeRate.rate_date == date.today()))).scalar_one_or_none()
    if row is None:
        db.add(ExchangeRate(currency=code, rate_date=date.today(), rate_to_kes=Decimal(str(rate)), source=RateSource.MANUAL,
                            notes="Entered in the currency registry"))
    else:
        row.rate_to_kes = Decimal(str(rate))   # same-day correction; refused by the database once a document used the rate
    await db.flush()


async def registry_rate(db: AsyncSession, obj: Currency):
    """The rate the registry shows: the latest exchange_rates record (KES and the base currency are 1)."""
    from app.services.finance_service import get_rate
    r = await get_rate(db, obj.code, None)
    return r.rate_to_kes if r is not None else obj.exchange_rate


async def create_currency(db: AsyncSession, data: CurrencyCreate) -> Currency:
    obj = Currency(**data.model_dump())
    db.add(obj)
    await db.flush()
    await record_registry_rate(db, obj, data.exchange_rate)
    await db.refresh(obj)
    return obj


async def update_currency(db: AsyncSession, obj: Currency, data: CurrencyUpdate) -> Currency:
    changes = data.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(obj, k, v)
    await db.flush()
    if "exchange_rate" in changes:
        await record_registry_rate(db, obj, changes["exchange_rate"])
    await db.refresh(obj)
    return obj


async def delete_currency(db: AsyncSession, obj: Currency) -> None:
    await db.delete(obj)
    await db.flush()
