"""M52 perf: a live session's last activity is written at most every ACTIVITY_WRITE_INTERVAL_S instead of on every request.
The security outcome must not change: a revoked, expired or idle session is still refused, and activity older than the interval
is still recorded so the idle timeout keeps moving forward. DB part needs M52_DB=1. Synthetic data only."""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


async def _family(db, *, last_activity_ago_s: float, revoked: bool = False, expired: bool = False):
    from app.models.auth_refresh_token import AuthRefreshToken
    from app.models.user import User
    now = datetime.now(timezone.utc)
    u = User(username=f"act-{uuid.uuid4().hex[:8]}", email=f"act-{uuid.uuid4().hex[:8]}@povu-demo.example.com", full_name="Activity Test",
             hashed_password="x", is_active=True)
    db.add(u)
    await db.flush()
    fam = uuid.uuid4()
    db.add(AuthRefreshToken(family_id=fam, user_id=u.id, token_hash=uuid.uuid4().hex, expires_at=now + (timedelta(days=-1) if expired else timedelta(days=7)),
                            last_activity_at=now - timedelta(seconds=last_activity_ago_s), revoked_at=now if revoked else None))
    await db.commit()
    return fam


async def _last_activity(db, fam):
    from sqlalchemy import text
    return (await db.execute(text("SELECT last_activity_at, revoked_at FROM auth_refresh_tokens WHERE family_id = :f"), {"f": fam})).one()


@pytest.mark.asyncio
async def test_recent_activity_is_not_rewritten_older_activity_is_and_dead_sessions_stay_dead(monkeypatch):
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal, engine
    from app.services import auth_refresh_tokens as rt
    monkeypatch.setattr(settings, "SESSION_INACTIVITY_TIMEOUT_MINUTES", 30)
    try:
        async with AsyncSessionLocal() as db:
            fresh = await _family(db, last_activity_ago_s=5)
            before = (await _last_activity(db, fresh))[0]
            assert await rt.touch_refresh_family_activity(db, fresh) is True
            await db.commit()
            assert (await _last_activity(db, fresh))[0] == before                    # within the interval: nothing was written

            older = await _family(db, last_activity_ago_s=rt.ACTIVITY_WRITE_INTERVAL_S + 60)
            before = (await _last_activity(db, older))[0]
            assert await rt.touch_refresh_family_activity(db, older) is True
            await db.commit()
            assert (await _last_activity(db, older))[0] > before                     # past the interval: activity is recorded

            idle = await _family(db, last_activity_ago_s=31 * 60)
            assert await rt.touch_refresh_family_activity(db, idle) is False         # idle past the timeout: refused
            await db.commit()

            revoked = await _family(db, last_activity_ago_s=1, revoked=True)
            assert await rt.touch_refresh_family_activity(db, revoked) is False      # recent activity does not revive a revoked session
            await db.commit()

            expired = await _family(db, last_activity_ago_s=1, expired=True)
            assert await rt.touch_refresh_family_activity(db, expired) is False
            await db.commit()
            assert await rt.touch_refresh_family_activity(db, uuid.uuid4()) is False  # unknown family
            await db.commit()
    finally:
        await engine.dispose()
