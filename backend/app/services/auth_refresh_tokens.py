from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.crud import audit as audit_crud
from app.models.audit_log import AuditEvent
from app.models.auth_refresh_token import AuthRefreshToken
from app.models.two_factor import TwoFAMethod, User2FASettings
from app.models.user import User
from app.services.auth_2fa_policy import requires_privileged_2fa


class InvalidRefreshToken(Exception):
    """Presented refresh credential is unknown, expired, or revoked."""


class RefreshTokenReuse(InvalidRefreshToken):
    """A consumed refresh token was replayed and its family was revoked."""


@dataclass(frozen=True)
class AuthTokenPair:
    access_token: str
    refresh_token: str
    family_id: uuid.UUID


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


ACTIVITY_WRITE_INTERVAL_S = 30   # how often a live session's last activity is written (see touch_refresh_family_activity)


def _new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def _expiry(now: datetime) -> datetime:
    return now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)


async def _lock_refresh_family(db: AsyncSession, family_id: uuid.UUID) -> None:
    """Serialize every family-wide mutation before taking individual token locks."""
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(str(family_id), 0))))


async def issue_auth_token_pair(db: AsyncSession, user_id: uuid.UUID | str) -> AuthTokenPair:
    """Create an access JWT and the first hashed refresh credential in a new family."""
    user_id = uuid.UUID(str(user_id))
    user = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None or not user.is_active:
        raise ValueError("Cannot issue an authentication session for a missing or inactive user")
    now = datetime.now(timezone.utc)
    family_id = uuid.uuid4()
    refresh_token = _new_refresh_token()
    db.add(AuthRefreshToken(
        family_id=family_id,
        user_id=user.id,
        token_hash=_token_hash(refresh_token),
        expires_at=_expiry(now),
        last_activity_at=now,
    ))
    return AuthTokenPair(
        access_token=create_access_token(
            str(user.id),
            session_id=str(family_id),
            session_version=user.auth_session_version,
        ),
        refresh_token=refresh_token,
        family_id=family_id,
    )


async def is_refresh_family_active(db: AsyncSession, family_id: uuid.UUID) -> bool:
    now = datetime.now(timezone.utc)
    return bool(await db.scalar(select(exists().where(
        AuthRefreshToken.family_id == family_id,
        AuthRefreshToken.revoked_at.is_(None),
        AuthRefreshToken.expires_at > now,
    ))))


async def touch_refresh_family_activity(
    db: AsyncSession,
    family_id: uuid.UUID,
) -> bool:
    """Record activity or revoke a family that exceeded the configured idle timeout."""
    # M52 perf: activity is recorded at most every ACTIVITY_WRITE_INTERVAL_S. A session whose activity was written that
    # recently is alive by definition, so one read answers the request: no lock, no UPDATE, no commit (this ran on EVERY
    # authenticated request). Anything else (older activity, revoked, expired, idle) takes the locked path below, unchanged.
    # Effect on the idle timeout: a session can end up to ACTIVITY_WRITE_INTERVAL_S earlier than the exact minute, never later.
    recent = func.clock_timestamp() - func.make_interval(0, 0, 0, 0, 0, 0, ACTIVITY_WRITE_INTERVAL_S)
    if await db.scalar(select(exists().where(
        AuthRefreshToken.family_id == family_id,
        AuthRefreshToken.revoked_at.is_(None),
        AuthRefreshToken.expires_at > func.clock_timestamp(),
        AuthRefreshToken.last_activity_at > recent,
    ))):
        return True
    await _lock_refresh_family(db, family_id)
    timeout = func.make_interval(0, 0, 0, 0, 0, settings.SESSION_INACTIVITY_TIMEOUT_MINUTES, 0)
    inactivity_cutoff = func.clock_timestamp() - timeout
    active_rows = await db.execute(
        update(AuthRefreshToken)
        .where(
            AuthRefreshToken.family_id == family_id,
            AuthRefreshToken.revoked_at.is_(None),
            AuthRefreshToken.expires_at > func.clock_timestamp(),
            AuthRefreshToken.last_activity_at > inactivity_cutoff,
        )
        .values(last_activity_at=func.greatest(AuthRefreshToken.last_activity_at, func.clock_timestamp()))
        .returning(AuthRefreshToken.id)
    )
    if active_rows.first() is not None:
        await db.commit()
        return True

    expired_rows = await db.execute(
        update(AuthRefreshToken)
        .where(
            AuthRefreshToken.family_id == family_id,
            AuthRefreshToken.revoked_at.is_(None),
            AuthRefreshToken.expires_at > func.clock_timestamp(),
            AuthRefreshToken.last_activity_at <= func.clock_timestamp() - timeout,
        )
        .values(revoked_at=func.clock_timestamp())
        .returning(AuthRefreshToken.user_id)
    )
    expired = expired_rows.first()
    if expired is not None:
        await audit_crud.log_event(
            db,
            event_type=AuditEvent.AUTH_SESSION_EXPIRED,
            actor_id=expired[0],
            target_type="auth_session",
            target_id=str(family_id),
            details={"reason": "inactivity_timeout", "timeout_minutes": settings.SESSION_INACTIVITY_TIMEOUT_MINUTES},
        )
        await db.commit()
    else:
        await db.commit()
    return False


async def _revoke_family(
    db: AsyncSession,
    family_id: uuid.UUID,
    now: datetime,
    user_id: uuid.UUID | None = None,
) -> int:
    conditions = [
        AuthRefreshToken.family_id == family_id,
        AuthRefreshToken.revoked_at.is_(None),
    ]
    if user_id is not None:
        conditions.append(AuthRefreshToken.user_id == user_id)
    result = await db.execute(
        update(AuthRefreshToken)
        .where(*conditions)
        .values(revoked_at=now)
    )
    return int(result.rowcount or 0)


async def rotate_refresh_token(db: AsyncSession, raw_token: str) -> tuple[AuthTokenPair, User]:
    """Atomically consume one refresh token and issue its sole successor."""
    identity = (await db.execute(
        select(AuthRefreshToken.family_id, AuthRefreshToken.user_id)
        .where(AuthRefreshToken.token_hash == _token_hash(raw_token))
    )).first()
    if identity is None:
        raise InvalidRefreshToken
    family_id, user_id = identity

    # User locking serializes this rotation against user-wide revocation and
    # session issuance. Every path takes the user lock before any family lock.
    user = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise InvalidRefreshToken

    # Acquire the family lock before any token-row lock. Otherwise a replay
    # holding the predecessor row and a rotation holding its successor can
    # deadlock while each updates every row in the family.
    await _lock_refresh_family(db, family_id)
    row = await db.scalar(
        select(AuthRefreshToken)
        .where(AuthRefreshToken.token_hash == _token_hash(raw_token))
        .with_for_update()
    )
    if row is None or row.revoked_at is not None:
        raise InvalidRefreshToken

    if await requires_privileged_2fa(db, user.id):
        two_fa = await db.scalar(
            select(User2FASettings).where(User2FASettings.user_id == user.id)
        )
        if not (
            two_fa
            and two_fa.is_enabled
            and two_fa.method == TwoFAMethod.TOTP
            and two_fa.secret_key
        ):
            now = await db.scalar(select(func.clock_timestamp()))
            if now is None:
                raise RuntimeError("Database clock_timestamp() returned no value")
            revoked_count = await _revoke_family(db, family_id, now, user.id)
            await audit_crud.log_event(
                db,
                event_type=AuditEvent.AUTH_SESSIONS_REVOKED,
                actor_id=user.id,
                target_type="auth_session",
                target_id=str(family_id),
                details={
                    "reason": "privileged_2fa_required",
                    "refresh_tokens_revoked": revoked_count,
                },
            )
            await db.commit()
            raise InvalidRefreshToken

    # Read database time after SELECT FOR UPDATE returns. A request that waited
    # for another rotation must evaluate expiry against the time it acquired
    # the lock, not a timestamp captured before the wait.
    now = await db.scalar(select(func.clock_timestamp()))
    if now is None:
        raise RuntimeError("Database clock_timestamp() returned no value")

    if row.consumed_at is not None:
        await _revoke_family(db, row.family_id, now)
        await audit_crud.log_event(
            db,
            event_type=AuditEvent.REFRESH_TOKEN_REUSE_DETECTED,
            actor_id=row.user_id,
            target_type="auth_session",
            target_id=str(row.family_id),
            details={"reason": "consumed_refresh_token_replayed"},
        )
        await db.commit()
        raise RefreshTokenReuse

    expires_at = row.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        row.revoked_at = now
        await db.commit()
        raise InvalidRefreshToken

    last_activity_at = row.last_activity_at
    if last_activity_at.tzinfo is None:
        last_activity_at = last_activity_at.replace(tzinfo=timezone.utc)
    if last_activity_at <= now - timedelta(minutes=settings.SESSION_INACTIVITY_TIMEOUT_MINUTES):
        await _revoke_family(db, row.family_id, now)
        await audit_crud.log_event(
            db,
            event_type=AuditEvent.AUTH_SESSION_EXPIRED,
            actor_id=row.user_id,
            target_type="auth_session",
            target_id=str(row.family_id),
            details={"reason": "inactivity_timeout", "timeout_minutes": settings.SESSION_INACTIVITY_TIMEOUT_MINUTES},
        )
        await db.commit()
        raise InvalidRefreshToken

    if not user.is_active:
        await _revoke_family(db, row.family_id, now)
        await db.commit()
        raise InvalidRefreshToken

    successor = _new_refresh_token()
    await db.execute(
        update(AuthRefreshToken)
        .where(
            AuthRefreshToken.family_id == row.family_id,
            AuthRefreshToken.revoked_at.is_(None),
            AuthRefreshToken.expires_at > now,
        )
        .values(last_activity_at=func.greatest(AuthRefreshToken.last_activity_at, func.clock_timestamp()))
    )
    next_row = AuthRefreshToken(
        family_id=row.family_id,
        user_id=row.user_id,
        token_hash=_token_hash(successor),
        # Rotation must not extend the session's absolute lifetime. T002 may
        # add a stricter inactivity policy, but each session keeps the expiry
        # established when the user logged in.
        expires_at=expires_at,
        last_activity_at=func.greatest(now, func.clock_timestamp()),
    )
    row.consumed_at = now
    db.add(next_row)
    await db.flush()
    row.replaced_by_id = next_row.id
    await audit_crud.log_event(
        db,
        event_type=AuditEvent.REFRESH_TOKEN_ROTATED,
        actor_id=row.user_id,
        target_type="auth_session",
        target_id=str(row.family_id),
        details={"refresh_token_id": str(row.id), "successor_id": str(next_row.id)},
    )
    return AuthTokenPair(
        access_token=create_access_token(
            str(user.id),
            session_id=str(row.family_id),
            session_version=user.auth_session_version,
        ),
        refresh_token=successor,
        family_id=row.family_id,
    ), user


async def revoke_all_user_sessions(db: AsyncSession, user_id: uuid.UUID) -> int:
    """Revoke every refresh family and increment the user's access-token version."""
    user = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        return 0

    # Login and refresh also lock this user row before issuing credentials, so
    # no concurrent session can slip between discovery and family revocation.
    family_ids = set((await db.scalars(
        select(AuthRefreshToken.family_id)
        .where(AuthRefreshToken.user_id == user_id, AuthRefreshToken.revoked_at.is_(None))
        .distinct()
    )).all())
    for family_id in sorted(family_ids, key=str):
        await _lock_refresh_family(db, family_id)

    user.auth_session_version += 1
    revoked_rows = await db.execute(
        update(AuthRefreshToken)
        .where(
            AuthRefreshToken.user_id == user_id,
            AuthRefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=func.clock_timestamp())
        .returning(AuthRefreshToken.id)
    )
    revoked_count = len(revoked_rows.all())
    await audit_crud.log_event(
        db,
        event_type=AuditEvent.AUTH_SESSIONS_REVOKED,
        actor_id=user_id,
        target_type="user",
        target_id=str(user_id),
        details={"reason": "user_logout_all", "refresh_tokens_revoked": revoked_count},
    )
    return revoked_count


async def revoke_refresh_family(
    db: AsyncSession,
    *,
    family_id: uuid.UUID | None,
    user_id: uuid.UUID,
    now: datetime | None = None,
) -> bool:
    """Revoke all refresh credentials and session-bound access JWTs in a family."""
    if family_id is None:
        return False
    await _lock_refresh_family(db, family_id)
    revoked = await _revoke_family(
        db,
        family_id,
        now or datetime.now(timezone.utc),
        user_id=user_id,
    )
    if revoked:
        await audit_crud.log_event(
            db,
            event_type=AuditEvent.REFRESH_TOKEN_REVOKED,
            actor_id=user_id,
            target_type="auth_session",
            target_id=str(family_id),
            details={"reason": "logout"},
        )
    return revoked > 0


async def refresh_family_for_token(
    db: AsyncSession,
    raw_token: str,
    user_id: uuid.UUID,
) -> uuid.UUID | None:
    row = await db.scalar(select(AuthRefreshToken).where(
        AuthRefreshToken.token_hash == _token_hash(raw_token),
        AuthRefreshToken.user_id == user_id,
    ))
    return row.family_id if row is not None else None
