"""Signed-in distributor-portal and supplier-portal users change their own password (POST /portal-self/password, /supplier-self/password).
Same rules as the staff /users/me/change-password: current password required, the shared password policy (length, upper, lower, digit,
common list, not the e-mail), then the session fingerprint changes so every OTHER session of that user ends. No database, no network:
the endpoint coroutines are called directly with a stub user and session. Synthetic POVU data only."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response

from app.core import external_auth as ext
from app.core.security import hash_password
from app.api.v1.endpoints import portal_self, supplier_self

OLD = "Povu-Old-Pass-1"


class StubDB:
    committed = 0

    async def commit(self):
        self.committed += 1


@pytest.fixture(autouse=True)
def _no_lockout_store(monkeypatch):
    failures = []

    async def allowed(key):
        return None

    async def failed(key):
        failures.append(key)

    monkeypatch.setattr(ext, "check_login_allowed", allowed)
    monkeypatch.setattr(ext, "record_login_failure", failed)
    return failures


def _user():
    return SimpleNamespace(id="11111111-1111-1111-1111-111111111111", email="buyer@shop.povu.example", password_hash=hash_password(OLD))


CASES = [(portal_self, "portal-self", "erp_portal_token"), (supplier_self, "supplier-self", "erp_supplier_token")]


@pytest.mark.asyncio
@pytest.mark.parametrize("mod,_base,cookie", CASES)
async def test_change_password_rules_and_session_revocation(mod, _base, cookie, _no_lockout_store):
    body = lambda cur, new: mod.PasswordIn(current_password=cur, new_password=new)     # noqa: E731
    user, db, resp = _user(), StubDB(), Response()

    with pytest.raises(HTTPException) as e:                                              # wrong current password
        await mod.change_password(body("not-it", "Another-Pass-22"), resp, user=user, db=db)
    assert e.value.status_code == 400 and _no_lockout_store                             # counted as a failed guess
    for weak in ("alllowercase123", "ALLUPPERCASE123", "NoDigitsHereAtAll"):            # policy: upper + lower + digit
        with pytest.raises(HTTPException) as e:
            await mod.change_password(body(OLD, weak), resp, user=user, db=db)
        assert e.value.status_code == 422 and e.value.detail["error"] == "password_policy_violation" and e.value.detail["violations"]
    with pytest.raises(HTTPException) as e:                                              # unchanged password
        await mod.change_password(body(OLD, OLD), resp, user=user, db=db)
    assert e.value.status_code == 422
    assert db.committed == 0 and ext.check_password(OLD, user.password_hash)[0]          # nothing was written

    before = user.password_hash
    out = await mod.change_password(body(OLD, "Fresh-Pass-2026"), resp, user=user, db=db)
    assert out == {"detail": "Password changed"} and db.committed == 1
    assert ext.check_password("Fresh-Pass-2026", user.password_hash)[0] and not ext.check_password(OLD, user.password_hash)[0]
    assert ext._fingerprint(before) != ext._fingerprint(user.password_hash)              # old cookies carry the old fingerprint: revoked
    assert cookie in resp.headers.get("set-cookie", "")                                  # this session continues with a fresh cookie
