"""M52 MK-2 + AU-7 follow-up.

1. sms_opt_outs: SMS opt-out register, a tenant table (company_id + FORCE ROW LEVEL SECURITY via app.db.tenancy; the phone key
   becomes unique per company). Created from the ORM definition (checkfirst).
2. m49_audience_sync_members.email_sha256_google: Google's own e-mail hash (gmail/googlemail dots removed). The shared
   email_sha256 stays the identity / suppression key. Backfill: members of Google syncs whose address is still in the audience
   get the Google hash now; the rest stay NULL and are computed at the next sync (audience_sync_service._fill_google).
Reversible: the column is dropped; the opt-out table is archived (it is consent evidence)."""
import hashlib

import sqlalchemy as sa
from alembic import op

from app.db import tenancy as T

revision = "20261202_0093"
down_revision = "20261202_0092"
branch_labels = None
depends_on = None

TABLE = "sms_opt_outs"


def _sha(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _google(email: str) -> str:
    local, _, domain = email.strip().lower().rpartition("@")
    return _sha(f"{local.replace('.', '') if domain in ('gmail.com', 'googlemail.com') else local}@{domain}")


def upgrade() -> None:
    import app.models  # noqa: F401
    from app.db.base import Base
    bind = op.get_bind()
    Base.metadata.tables[TABLE].create(bind=bind, checkfirst=True)
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    T.convert_uniques(bind, TABLE)

    bind.exec_driver_sql("ALTER TABLE m49_audience_sync_members ADD COLUMN IF NOT EXISTS email_sha256_google varchar(64)")
    known = {}
    for (email,) in bind.exec_driver_sql("SELECT DISTINCT email FROM mkt_audience_members WHERE email LIKE '%@%'"):
        known[_sha(email.strip().lower())] = _google(email)
    rows = bind.exec_driver_sql(
        "SELECT m.sync_id, m.email_sha256 FROM m49_audience_sync_members m JOIN m49_audience_syncs s ON s.id = m.sync_id "
        "WHERE s.provider = 'google' AND m.email_sha256_google IS NULL").fetchall()
    for sync_id, h in rows:
        if h in known:
            bind.execute(sa.text("UPDATE m49_audience_sync_members SET email_sha256_google = :g WHERE sync_id = :s AND email_sha256 = :h"),
                         {"g": known[h], "s": sync_id, "h": h})


def downgrade() -> None:
    from app.db.downgrade_archive import archive_tables
    bind = op.get_bind()
    bind.exec_driver_sql("ALTER TABLE m49_audience_sync_members DROP COLUMN IF EXISTS email_sha256_google")
    T.forget_tenant_table(bind, TABLE)
    archive_tables(bind, [TABLE], "0093")
