"""M52 R03: a wrong current password on /users/me/change-password answers 400, not 401.
A 401 makes the frontend treat the session as expired (refresh, then logout) instead of showing the form error."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints import users
from app.core.security import hash_password


@pytest.mark.asyncio
async def test_wrong_current_password_is_a_400_form_error():
    user = SimpleNamespace(username="m52.persona", hashed_password=hash_password("Povu-Right-2026x"))
    body = users._ChangePasswordRequest(current_password="Povu-Wrong-2026x", new_password="Povu-New-2026xy")
    with pytest.raises(HTTPException) as e:
        await users.change_own_password(body, request=None, db=None, current_user=user)
    assert e.value.status_code == 400 and "incorrect" in e.value.detail
