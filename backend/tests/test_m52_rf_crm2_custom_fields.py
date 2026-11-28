"""M52 RF CRM-2 (partial): custom fields on CRM records can be created, edited, validated, given values and disabled.

DB part needs M52_DB=1. Filtering CRM records BY a custom field and showing custom fields as list-view columns are covered by the
second test (svc.get_records cf_field/cf_value, custom_fields_service.columns_for; filterable_flag is honoured). Synthetic POVU data only.
"""
from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio

from app.schemas.custom_fields import CustomFieldCreate, CustomFieldUpdate, FieldOptionCreate, FieldValuesSet, ValidationRuleCreate

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


@pytest.mark.asyncio
async def test_crm_custom_field_create_edit_values_disable():
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.custom_fields import CustomFieldValue, EntityType, FieldType, ValidationRuleType
    from app.services import custom_fields_service as cf

    s = uuid.uuid4().hex[:6]
    tier, shelf = f"outlet_tier_{s}", f"shelf_facings_{s}"
    rec_a, rec_b = str(uuid.uuid4()), str(uuid.uuid4())      # CRM record ids (values are keyed by entity id)
    async with AsyncSessionLocal() as db:
        f_tier = await cf.create_field(db, CustomFieldCreate(
            field_code=tier, field_label="Outlet tier", entity_type=EntityType.CRM_RECORD, field_type=FieldType.SELECT,
            filterable_flag=True, options=[FieldOptionCreate(option_value="GOLD", option_label="Gold outlet"),
                                           FieldOptionCreate(option_value="SILVER", option_label="Silver outlet")]))
        f_shelf = await cf.create_field(db, CustomFieldCreate(
            field_code=shelf, field_label="POVU AllClean 1 L facings", entity_type=EntityType.CRM_RECORD,
            field_type=FieldType.NUMBER, required_flag=True,
            validation_rules=[ValidationRuleCreate(rule_type=ValidationRuleType.MIN, rule_value="1", error_message="at least one facing")]))
        assert f_tier.field_code == tier and sorted(o.option_value for o in f_tier.options) == ["GOLD", "SILVER"]
        assert f_shelf.required_flag and len(f_shelf.validation_rules) == 1

        mine = {f.field_code for f in await cf.get_entity_fields(db, EntityType.CRM_RECORD)}
        assert {tier, shelf} <= mine

        # edit the definition
        upd = await cf.update_field(db, f_tier.custom_field_id, CustomFieldUpdate(field_label="Outlet tier (POVU)", filterable_flag=False))
        assert upd.field_label == "Outlet tier (POVU)" and upd.filterable_flag is False and upd.field_code == tier

        # validation: required, option list, rule
        bad = await cf.validate_values(db, EntityType.CRM_RECORD, {tier: "BRONZE", shelf: 0})
        errs = {e.field_code: e.errors for e in bad.errors}
        assert not bad.valid and "Invalid option" in errs[tier][0] and errs[shelf] == ["at least one facing"]
        missing = await cf.validate_values(db, EntityType.CRM_RECORD, {tier: "GOLD"})
        assert not missing.valid and shelf in {e.field_code for e in missing.errors}
        assert not any(e.field_code in (tier, shelf) for e in (await cf.validate_values(db, EntityType.CRM_RECORD, {tier: "GOLD", shelf: 4})).errors)

        # values for two records, then edit one of them
        out_a = await cf.set_values(db, EntityType.CRM_RECORD, rec_a, FieldValuesSet(values={tier: "GOLD", shelf: 4}))
        await cf.set_values(db, EntityType.CRM_RECORD, rec_b, FieldValuesSet(values={tier: "SILVER", shelf: 2}))
        by = {v.field_code: v for v in out_a}
        assert by[tier].value == "GOLD" and by[tier].display_value == "Gold outlet" and by[shelf].value == 4
        edited = await cf.set_values(db, EntityType.CRM_RECORD, rec_a, FieldValuesSet(values={tier: "SILVER", shelf: 6}))
        by = {v.field_code: v for v in edited}
        assert by[tier].value == "SILVER" and by[shelf].value == 6
        rows = (await db.execute(select(CustomFieldValue).where(CustomFieldValue.entity_id == rec_a,
                                                                 CustomFieldValue.custom_field_id.in_([f_tier.custom_field_id, f_shelf.custom_field_id])))).scalars().all()
        assert len(rows) == 2                                           # edited in place, not duplicated
        other = {v.field_code: v.value for v in await cf.get_values(db, EntityType.CRM_RECORD, rec_b)}
        assert other[tier] == "SILVER" and other[shelf] == 2           # the other record is untouched

        # disable: no longer offered for new entry, stored values stay in the table
        await cf.disable_field(db, f_tier.custom_field_id)
        assert tier not in {f.field_code for f in await cf.get_entity_fields(db, EntityType.CRM_RECORD)}
        assert tier not in {v.field_code for v in await cf.get_values(db, EntityType.CRM_RECORD, rec_a)}
        kept = (await db.execute(select(CustomFieldValue).where(CustomFieldValue.custom_field_id == f_tier.custom_field_id))).scalars().all()
        assert len(kept) == 2


@pytest.mark.asyncio
async def test_crm_records_filter_by_custom_field_and_list_columns():
    from app.db.session import AsyncSessionLocal
    from app.models.custom_fields import EntityType, FieldType
    from app.schemas.crm import CRMRecordCreate
    from app.services import crm_pipeline_service as svc, custom_fields_service as cf

    s = uuid.uuid4().hex[:6]
    tier, hidden = f"outlet_tier_{s}", f"internal_note_{s}"
    async with AsyncSessionLocal() as db:
        await cf.create_field(db, CustomFieldCreate(
            field_code=tier, field_label="Outlet tier", entity_type=EntityType.CRM_RECORD, field_type=FieldType.SELECT,
            filterable_flag=True, options=[FieldOptionCreate(option_value="GOLD", option_label="Gold outlet"),
                                           FieldOptionCreate(option_value="SILVER", option_label="Silver outlet")]))
        await cf.create_field(db, CustomFieldCreate(
            field_code=hidden, field_label="Internal note", entity_type=EntityType.CRM_RECORD, field_type=FieldType.TEXT,
            filterable_flag=False))
        gold = await svc.create_record(db, CRMRecordCreate(company_name=f"POVU Gold Mart {s}"))
        silver = await svc.create_record(db, CRMRecordCreate(company_name=f"POVU Silver Mart {s}"))
        await cf.set_values(db, EntityType.CRM_RECORD, str(gold.id), FieldValuesSet(values={tier: "GOLD", hidden: "x"}))
        await cf.set_values(db, EntityType.CRM_RECORD, str(silver.id), FieldValuesSet(values={tier: "SILVER"}))

        got = await svc.get_records(db, cf_field=tier, cf_value="GOLD", limit=500)
        assert {r.id for r in got} == {gold.id}                       # only the GOLD outlet
        got = await svc.get_records(db, cf_field=tier, cf_value="SILVER", limit=500)
        assert {r.id for r in got} == {silver.id}
        assert gold.id in {r.id for r in await svc.get_records(db, limit=500)}   # no filter: unchanged

        # a field with filterable_flag=False (and an unknown code) is refused, not silently ignored
        for code in (hidden, "no_such_field"):
            with pytest.raises(cf.CustomFieldFilterError):
                await svc.get_records(db, cf_field=code, cf_value="x")

        cols = await cf.columns_for(db, EntityType.CRM_RECORD, [str(gold.id), str(silver.id)], [tier, hidden])
        assert cols[str(gold.id)][tier] == "Gold outlet" and cols[str(gold.id)][hidden] == "x"
        assert cols[str(silver.id)] == {tier: "Silver outlet"}
