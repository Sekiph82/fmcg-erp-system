"""M60.G4 (INT-061..075) data-sync targets: registry shape, modes, permissions and field maps (no DB).

The DB behaviour (exports against real rows, two-person approval, tenancy) is in test_m60_g4_sync_targets_db.py.
"""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import data_sync_service as dss
from app.services import m50_sync_registry as reg
from app.services import m60_sync_targets as m60

READ = {"supplier_price_revs", "packaging_specs", "recipes", "recipe_items", "boms", "bom_lines", "production_orders", "qc_specs",
        "qc_results", "lots", "serial_numbers", "employees", "utility_devices"}
WRITE = {"machines", "warehouses", "warehouse_zones", "storage_locations", "distributors", "utility_readings"}
PROPOSE = {"supplier_prices", "maintenance_orders", "shipments"}


def _user(*codes, superuser=False):
    plist = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=1, username="u", is_superuser=superuser, access_scopes=[],
                           roles=[SimpleNamespace(name="r", is_active=True, permissions=plist, access_scopes=[])])


def test_every_group_is_registered_with_the_owner_mode():
    for t in READ:
        assert dss.TARGETS[t]["mode"] == "read_only", t
    for t in WRITE:
        assert dss.TARGETS[t].get("mode", "write") == "write", t
    for t in PROPOSE:
        assert dss.TARGETS[t]["mode"] == "propose" and dss.TARGETS[t]["flat"], t
        assert callable(dss.TARGETS[t]["validate"]) and callable(dss.TARGETS[t]["apply"])
    assert {"machines", "maintenance_orders", "supplier_prices"} <= set(dss.TARGETS)
    # brand/product images are Brand Vault's, never a sync target
    assert not any("image" in t or "brand" in t for t in dss.TARGETS)


def test_target_names_fit_the_column_and_keys_are_fields():
    for t in m60.SPECS:
        assert len(t) <= 20, t
        spec = dss.TARGETS[t]
        assert spec["key"] in spec["fields"], t
        for r in spec.get("required", []):
            assert r in spec["fields"], (t, r)
        for f, (col, tgt) in (spec.get("refs") or {}).items():
            assert f in spec["fields"] and tgt in dss.TARGETS, (t, f)
        if spec.get("mode", "write") != "write":
            assert spec["perm"] == () or spec["mode"] == "propose"
        assert callable(spec.get("exporter")) or spec.get("mode", "write") == "write", t


def test_dependency_order_puts_parents_first():
    order = reg.order(list(dss.TARGETS))
    for t, deps in reg.DEPENDS.items():
        for d in deps:
            assert order.index(d) < order.index(t), (d, t)
    assert order.index("warehouses") < order.index("warehouse_zones") < order.index("storage_locations")
    assert order.index("utility_devices") < order.index("utility_readings")


@pytest.mark.parametrize("target", sorted(READ))
def test_read_targets_refuse_inbound_even_for_a_superuser(target):
    from app.api.v1.endpoints.data_sync import _may_run
    spec = dss.TARGETS[target]
    with pytest.raises(dss.SyncError) as e:
        dss.validate_mapping(target, spec["key"], [{"target": spec["key"], "source": "k"}], direction="IN")
    assert e.value.status == 409
    with pytest.raises(HTTPException) as h:
        _may_run(_user(superuser=True), SimpleNamespace(target=target, direction="IN", mapping=[]))
    assert h.value.status_code == 409
    dss.validate_mapping(target, spec["key"], [{"target": spec["key"], "source": "k"}], direction="OUT")   # reading is fine


@pytest.mark.parametrize("target", sorted(READ | WRITE | PROPOSE))
def test_export_needs_the_view_right_and_a_clerk_without_it_is_refused(target):
    from app.api.v1.endpoints.data_sync import _may_run
    spec = dss.TARGETS[target]
    sync = SimpleNamespace(target=target, direction="OUT", mapping=[])
    with pytest.raises(HTTPException) as h:
        _may_run(_user("helpdesk.view"), sync)
    assert h.value.status_code == 403
    _may_run(_user(*spec["view_perm"][:1]), sync)


@pytest.mark.parametrize("target", sorted(WRITE | PROPOSE))
def test_inbound_needs_the_domain_create_or_edit_right(target):
    from app.api.v1.endpoints.data_sync import _may_run
    spec = dss.TARGETS[target]
    sync = SimpleNamespace(target=target, direction="IN", mapping=[])
    with pytest.raises(HTTPException) as h:
        _may_run(_user("helpdesk.view"), sync)
    assert h.value.status_code == 403
    _may_run(_user(spec["perm"][0]), sync)


def test_employees_expose_no_pay_or_bank_fields_and_need_an_hr_right():
    f = set(dss.TARGETS["employees"]["fields"])
    assert not f & {"bank_account", "mpesa_number", "salary_grade", "payment_method", "phone", "email", "national_id"}
    assert all(p.startswith("hr.") for p in dss.TARGETS["employees"]["view_perm"])
    assert dss.TARGETS["employees"]["default_enabled"] is False and dss.TARGETS["employees"]["gated"]


def test_credit_terms_of_distributors_stay_admin_only():
    assert {"credit_limit", "payment_terms_days"} <= dss.CONTROLLED_FIELDS
    spec = dss.TARGETS["distributors"]
    assert spec["key"] == "code" and spec["fields"]["status"] == "enum:DistributorStatus"
    assert dss.check_type("enum:DistributorStatus", "suspended") == "SUSPENDED"
    assert dss.check_type("enum:MachineFamily", "filling") == "FILLING"
    assert dss.check_type("enum:WarehouseType", "raw material") == "RAW_MATERIAL"


def test_supplier_price_key_is_derived_and_courier_states_are_checked():
    spec = dss.TARGETS["supplier_prices"]
    assert spec["derive_key"]({"supplier_code": "S1", "material_code": "M1"}) == "S1|M1"
    assert "price_key" not in spec["required"]
    dss.validate_mapping("supplier_prices", "price_key", [{"target": "supplier_code", "source": "s"}, {"target": "material_code", "source": "m"},
                                                          {"target": "unit_price", "source": "p"}], direction="IN")
    assert "DELIVERED" in m60.COURIER_STATES
