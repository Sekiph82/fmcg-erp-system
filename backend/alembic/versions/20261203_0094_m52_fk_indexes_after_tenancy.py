"""M52 perf: give back the foreign-key lookups that the multi-company re-keying took away.

The tenancy migration turned unique keys such as so_lines(so_id, line_no) into (company_id, so_id, line_no). The parent column is no
longer the leading column of any index, so "all lines of this order" became a sequential scan of the whole child table. Found by
the load test: GET /analytics/sales timed out on every call at 250k orders / 500k lines (one correlated sum per order, each a
500k-row scan).

For every single-column foreign key that
  - is the second column of a unique index led by company_id, and
  - is not the leading column of any index,
this creates a plain b-tree index on that column (CREATE INDEX IF NOT EXISTS, no data change). The list is read from the catalog,
so tables added later by the same re-keying helper are covered too. Downgrade drops exactly the indexes this revision created
(their names start with ix_m52fk_)."""
import hashlib

import sqlalchemy as sa
from alembic import op

revision = "20261203_0094"
down_revision = "20261202_0093"
branch_labels = None
depends_on = None

PREFIX = "ix_m52fk_"

FIND = sa.text("""
    SELECT DISTINCT c.conrelid::regclass::text AS tbl, a.attname AS col
    FROM pg_constraint c
    JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
    WHERE c.contype = 'f' AND array_length(c.conkey, 1) = 1 AND c.connamespace = 'public'::regnamespace
      AND NOT EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1])
      AND EXISTS (
            SELECT 1 FROM pg_index i
            JOIN pg_attribute lead ON lead.attrelid = i.indrelid AND lead.attnum = i.indkey[0]
            WHERE i.indrelid = c.conrelid AND i.indisunique AND i.indnatts >= 2
              AND lead.attname = 'company_id' AND i.indkey[1] = c.conkey[1])
    ORDER BY 1, 2
""")


def index_name(table: str, column: str) -> str:
    name = f"{PREFIX}{table}_{column}"
    if len(name) <= 63:          # PostgreSQL identifier limit
        return name
    return f"{PREFIX}{hashlib.md5(f'{table}.{column}'.encode()).hexdigest()[:16]}_{column}"[:63]


def upgrade() -> None:
    bind = op.get_bind()
    for table, column in bind.execute(FIND).all():
        bind.execute(sa.text(f'CREATE INDEX IF NOT EXISTS "{index_name(table, column)}" ON "{table}" ("{column}")'))


def downgrade() -> None:
    bind = op.get_bind()
    names = bind.execute(sa.text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND indexname LIKE :p"),
                         {"p": PREFIX.replace("_", "\\_") + "%"}).scalars().all()
    for name in names:
        bind.execute(sa.text(f'DROP INDEX IF EXISTS "{name}"'))
