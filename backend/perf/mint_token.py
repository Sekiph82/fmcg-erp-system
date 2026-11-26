"""Benchmark-only: mint an access token for the seeded admin of the DISPOSABLE perf DB (the real login path forces TOTP
enrolment for superusers). Refuses any DATABASE_URL whose database name does not start with m52_.
Usage: M52_TOKEN=$(python perf/mint_token.py m52admin)   (env as for the backend)"""
import asyncio, sys
from sqlalchemy import select


async def main(username):
    from app.core.config import settings
    assert settings.DATABASE_URL.rsplit("/", 1)[-1].startswith("m52_"), "refusing: not a disposable m52_* database"
    from app.db.session import AsyncSessionLocal
    from app.models.user import User
    from app.services.auth_refresh_tokens import issue_auth_token_pair
    async with AsyncSessionLocal() as db:
        u = (await db.execute(select(User).where(User.username == username))).scalar_one()
        from app.models.two_factor import TwoFAMethod, User2FASettings   # privileged users must have TOTP enabled to pass get_current_user
        row = (await db.execute(select(User2FASettings).where(User2FASettings.user_id == u.id))).scalar_one_or_none()
        if not row:
            row = User2FASettings(user_id=u.id); db.add(row)
        row.is_enabled, row.method, row.secret_key = True, TwoFAMethod.TOTP, "JBSWY3DPEHPK3PXP"   # RFC example secret, disposable DB only
        await db.flush()
        pair = await issue_auth_token_pair(db, u.id)
        await db.commit()
        print(pair.access_token)

asyncio.run(main(sys.argv[1]))
