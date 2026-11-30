"""M52 G30: deleting a stock movement is governed by stock_movement.delete plus the warehouse scope.
It used to ask inventory.receive/dispatch: a COO or warehouse operator holding stock_movement.delete was always refused, and the
right itself was never checked (inventory.receive_all alone could delete)."""
import uuid
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints.inventory import _require_movement_delete_scope
from app.core.deps import require_permission
from app.api.v1.endpoints import inventory
from app.models.inventory import MovementType

WH = uuid.uuid4()
OTHER = uuid.uuid4()
RECEIPT = NS(movement_type=MovementType.RECEIPT, source_warehouse_id=None, destination_warehouse_id=WH)


def user(*codes, scopes=()):
    role = NS(is_active=True, permissions=[NS(code=c, is_active=True) for c in codes], access_scopes=[])
    return NS(is_superuser=False, roles=[role], access_scopes=list(scopes))


def scope(wh, **flags):
    return NS(scope_type="warehouse", scope_id=str(wh), is_active=True, **flags)


def allowed(u, mv=RECEIPT):
    try:
        _require_movement_delete_scope(u, mv)
        return True
    except HTTPException as e:
        assert e.status_code == 403
        return False


def test_plain_right_without_scopes_is_company_wide():   # the COO case
    assert allowed(user("stock_movement.delete"))


def test_scoped_user_needs_a_scope_row_that_allows_delete():   # the warehouse operator case
    assert not allowed(user("stock_movement.delete", scopes=[scope(WH, can_view=True, can_edit=True, can_delete=False)]))
    assert allowed(user("stock_movement.delete", scopes=[scope(WH, can_view=True, can_delete=True)]))
    assert not allowed(user("stock_movement.delete", scopes=[scope(OTHER, can_delete=True)]))


def test_delete_all_ignores_scopes_and_a_transfer_needs_both_warehouses():
    assert allowed(user("stock_movement.delete_all", scopes=[scope(OTHER, can_delete=False)]))
    transfer = NS(movement_type=MovementType.TRANSFER, source_warehouse_id=WH, destination_warehouse_id=OTHER)
    assert not allowed(user("stock_movement.delete", scopes=[scope(WH, can_delete=True)]), transfer)


def test_endpoint_requires_the_delete_permission():
    route = next(r for r in inventory.router.routes if r.path.endswith("/movements/{movement_id}") and "DELETE" in r.methods)
    dep = next(d for d in route.dependant.dependencies if d.name == "current_user")
    assert dep.call.__qualname__ == require_permission("stock_movement", "delete").__qualname__
    assert "stock_movement" in repr(dep.call.__closure__ and [c.cell_contents for c in dep.call.__closure__])


def test_the_warehouse_action_right_still_counts_as_scope():   # owner: global role scope, inventory.receive_all
    assert allowed(user("stock_movement.delete", "inventory.receive_all", scopes=[scope(OTHER, can_delete=False)]))
