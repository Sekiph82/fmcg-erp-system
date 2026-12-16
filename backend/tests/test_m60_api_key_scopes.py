"""M60 INT-035: per-module / per-action API key scopes, backward compatible with read/write/admin keys. No DB."""
import pytest

from app.core.api_key_scopes import allows, canonicalize, catalog, has_write_power, request_modules


def ok(scopes, method, path):
    return allows(set(scopes.split(",")), method, path)[0]


def test_legacy_keys_behave_as_before():
    assert canonicalize(" WRITE, read ") == "read,write" and canonicalize("admin") == "admin"
    for bad in ("", "read,read", "read,unknown", "admin,read", "inventory:", "nomodule:read", "inventory:Read x"):
        with pytest.raises(ValueError):
            canonicalize(bad)
    assert ok("read", "GET", "/api/v1/inventory/stock") and not ok("read", "POST", "/api/v1/inventory/stock")
    assert ok("write", "POST", "/api/v1/sales/orders/") and ok("read,write", "DELETE", "/api/v1/anything/x")


def test_module_read_write_and_isolation():
    assert ok("inventory:read", "GET", "/api/v1/inventory/stock")
    assert not ok("inventory:read", "POST", "/api/v1/inventory/stock")            # read only
    assert not ok("inventory:read", "GET", "/api/v1/sales/orders/")               # other module
    assert ok("inventory:write", "PATCH", "/api/v1/inventory/stock/1") and ok("inventory:write", "GET", "/api/v1/inventory/x")
    assert ok("inventory:*", "DELETE", "/api/v1/inventory/x")
    allowed, need = allows({"inventory:read"}, "POST", "/api/v1/sales/orders/")
    assert not allowed and need.endswith(":write")


def test_two_segment_module_and_legacy_read_plus_narrow_write():
    assert ok("sales_orders:write", "POST", "/api/v1/sales/orders/")
    assert not ok("sales_orders:write", "POST", "/api/v1/sales/customers/")
    assert ok("read,sales_orders:write", "GET", "/api/v1/finance/invoices") and ok("read,sales_orders:write", "POST", "/api/v1/sales/orders/")
    assert not ok("read,sales_orders:write", "POST", "/api/v1/finance/invoices")


def test_named_action_scope_for_ecosystem_commands():
    assert canonicalize("ecosystem:commands") == "ecosystem:commands"
    assert ok("ecosystem:commands", "POST", "/api/v1/sync/commands")                # /sync is the ecosystem module
    assert not ok("ecosystem:commands", "POST", "/api/v1/sync/pull")                # not the commands action
    assert not ok("ecosystem:commands", "GET", "/api/v1/sync/commands")             # a named action is not a read right
    assert not ok("ecosystem:commands", "POST", "/api/v1/inventory/commands")


def test_write_power_and_catalog():
    assert has_write_power({"write"}) and has_write_power({"ecosystem:commands"}) and not has_write_power({"read", "inventory:read"})
    c = catalog()
    assert {"inventory", "sales", "ecosystem"} <= set(c["modules"]) and c["legacy"] == ["read", "write", "admin"]
    assert request_modules("/api/v1/sales/orders/9f8e7d6c-1111-2222-3333-444455556666")[0] >= {"sales", "sales_orders"}
    assert canonicalize("sales_orders:write,read") == "read,sales_orders:write"
