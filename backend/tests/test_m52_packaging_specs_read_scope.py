"""M52 G31: the packaging-spec release list is readable by own-scope quality readers (read_only_auditor), as the page guard allows.

Found by the persona matrix: the page opened for the auditor but every read answered 403 because the API asked for the plain
`quality.view` grant only. No database needed.
"""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints import packaging_specs


def _user(*codes):
    role = SimpleNamespace(is_active=True, permissions=[SimpleNamespace(code=c, is_active=True) for c in codes])
    return SimpleNamespace(is_superuser=False, roles=[role])


def _read_checks():
    out = []
    for r in packaging_specs.router.routes:
        if "GET" in r.methods:
            out += [d.dependency for d in r.dependencies]
    return out


def _run(check, user):
    return asyncio.run(check(request=SimpleNamespace(method="GET"), current_user=user))


def test_own_scope_reader_may_read_packaging_specs():
    checks = _read_checks()
    assert len(checks) == 3
    for c in checks:
        assert _run(c, _user("quality.view_own_scope"))


def test_reader_without_quality_right_is_refused():
    for c in _read_checks():
        with pytest.raises(HTTPException) as e:
            _run(c, _user("inventory.view"))
        assert e.value.status_code == 403
