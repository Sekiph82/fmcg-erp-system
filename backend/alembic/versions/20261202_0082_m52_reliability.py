"""M52 reliability: central dead-letter store (m52_dead_letters) and its decision trail (m52_dead_letter_events).

Tables are created from their ORM definitions (checkfirst), like 0075-0081. Downgrade archives both tables (they are evidence of
failed/unknown external work and of who replayed or reconciled it) instead of dropping them (audit F3 rule).
"""

from alembic import op

revision = "20261202_0082"
down_revision = "20261201_0081"
branch_labels = None
depends_on = None

TABLES = ["m52_dead_letters", "m52_dead_letter_events"]
EVIDENCE = list(TABLES)


def _tables():
    import app.models  # noqa: F401
    from app.db.base import Base
    return [Base.metadata.tables[n] for n in TABLES]


def upgrade() -> None:
    bind = op.get_bind()
    for t in _tables():
        t.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    from app.db.downgrade_archive import archive_tables
    bind = op.get_bind()
    archive_tables(bind, [n for n in reversed(TABLES) if n in EVIDENCE], "0082")
    for t in reversed(_tables()):
        if t.name not in EVIDENCE:
            t.drop(bind=bind, checkfirst=True)
