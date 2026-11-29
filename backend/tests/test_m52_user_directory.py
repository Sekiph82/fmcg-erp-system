"""M52 G08: colleague pickers (e-signature signers, routing rules, assignees) read GET /users/lookup/directory. It lists the active
staff of the caller's ACTIVE company with name, username and work e-mail only, to any signed-in staff user. GET /users stays the
admin list (it showed nothing to non-admins, so they could not pick a signer). DB part needs M52_DB=1. Synthetic data only."""
import os
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


@pytest.mark.asyncio
async def test_directory_lists_active_colleagues_of_the_active_company_only():
    from app.api.v1.endpoints import users as ep
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company, UserCompanyAccess
    from app.models.user import User
    from app.schemas.user import UserDirectoryEntry
    from app.services.company_users import active_company

    s = uuid.uuid4().hex[:6]
    try:
        async with AsyncSessionLocal() as db:
            here = await active_company(db)
            other = Company(name=f"POVU Uganda (synthetic {s})", short_code=f"U{s}"[:20])
            db.add(other)

            def user(tag, active=True):
                return User(username=f"dir{s}-{tag}", email=f"dir{s}-{tag}@povu-demo.example.com", full_name=f"Dir{s} {tag.title()}",
                            hashed_password="x", is_active=active)

            amina, baraka, left, abroad, nowhere = user("amina"), user("baraka"), user("left", active=False), user("abroad"), user("nowhere")
            db.add_all([amina, baraka, left, abroad, nowhere])
            await db.flush()
            db.add_all([UserCompanyAccess(user_id=u.id, company_id=here) for u in (amina, baraka, left)]
                       + [UserCompanyAccess(user_id=abroad.id, company_id=other.id)])
            await db.flush()
            caller = SimpleNamespace(id=baraka.id, username=baraka.username, is_superuser=False, roles=[], access_scopes=[])   # no users.view, not a company admin

            page = await ep.user_directory(search=f"dir{s}", limit=20, db=db, current_user=caller)
            assert [u.username for u in page.items] == [amina.username, baraka.username] and page.total == 2   # inactive, other company, no company: hidden
            assert set(UserDirectoryEntry.model_fields) == {"id", "full_name", "username", "email"}               # no roles, no flags
            assert [u.username for u in (await ep.user_directory(search="AMINA", limit=20, db=db, current_user=caller)).items
                    if u.username.startswith(f"dir{s}")] == [amina.username]                                     # case-insensitive search
            assert (await ep.user_directory(search=f"dir{s}", limit=1, db=db, current_user=caller)).total == 2      # total is not cut by the limit

            assert (await ep.user_directory_entry(amina.id, db=db, current_user=caller)).username == amina.username
            for hidden in (left, abroad, nowhere):
                with pytest.raises(HTTPException) as e:
                    await ep.user_directory_entry(hidden.id, db=db, current_user=caller)
                assert e.value.status_code == 404
            await db.rollback()
    finally:
        await engine.dispose()
