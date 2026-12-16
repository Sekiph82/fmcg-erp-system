"""M60.G10 without a database: which dealer routes a CONNECT (Matrix) session may call, and that every dealer notice exists in EN/SW/TR."""
import uuid

import pytest

from app.core import external_auth as ext

ID = str(uuid.uuid4())


@pytest.mark.parametrize("path", ["me", "retailers", "orders", f"orders/{ID}", f"orders/{ID}/accept", f"orders/{ID}/reject", f"orders/{ID}/deliver",
                                   "stock", "stock/adjust", "purchases", f"purchases/{ID}/receive", "prices", f"prices/{ID}"])
def test_connect_may_use_dealer_screens(path):
    assert ext.CONNECT_DEALER_PATHS.match(f"/api/v1/dealer-self/{path}")


@pytest.mark.parametrize("path", ["/api/v1/dealer-self/", "/api/v1/dealer-self/orders/x", f"/api/v1/dealer-self/orders/{ID}/other", "/api/v1/dealer-network/dealers",
                                   f"/api/v1/dealer-self/../portal-self/me", "/api/v1/dealer-self/orders/%s/accept/extra" % ID])
def test_connect_cannot_reach_anything_else(path):
    assert not ext.CONNECT_DEALER_PATHS.match(path)


def test_dealer_notices_exist_in_every_language():
    from app.services.connect_partner_events import TEXT
    keys = {k for k in TEXT["en"] if k.startswith("dord:")}
    assert keys == {f"dord:{s}" for s in ("PENDING", "ACCEPTED", "REJECTED", "DELIVERED", "CANCELLED")}
    for lang in ("sw", "tr"):
        assert keys <= set(TEXT[lang])
