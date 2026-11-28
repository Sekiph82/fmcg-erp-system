"""M52 review finding DI-3: Parquet schema evolution (no DB, no network).

The repo has typed Parquet write/read (parquet_service) and a per-file reader in data-sync; it has NO code that merges several
Parquet files, so this test pins what exists: files written before and after a column was added, or after a column became a
masked (string) column, are each read without losing any value; the later file's extra column is returned (not dropped); the
earlier file simply has no such key; the file's own footer lists the columns it was written with; and data-sync turns both
generations into JSON-safe rows for the same mapping. Synthetic POVU data only.
"""
import base64
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.services import data_sync_service as dss
from app.services import parquet_service as pqs

T0 = datetime(2026, 11, 20, 8, 30, tzinfo=timezone.utc)
V1 = ["id", "code", "name"]
V2 = [*V1, "credit_limit"]                                  # a column added later


def _rows(n, with_limit=True):
    out = []
    for i in range(n):
        r = {"id": uuid.UUID(int=100 + i), "code": f"POVU-C{i}", "name": f"POVU Duka {i}"}
        if with_limit:
            r["credit_limit"] = Decimal("15000.50") + i
        out.append(r)
    return out


def _file(rows, cols, masked=()):
    return pqs.write(rows, pqs.dataset_types("customers", cols, masked), {"dataset": "customers", "exported_at": T0.isoformat()})


def test_added_column_is_read_from_the_later_file_and_absent_from_the_earlier_one():
    old, new = _file(_rows(2, with_limit=False), V1), _file(_rows(3), V2)
    r1, i1 = pqs.read(old)
    r2, i2 = pqs.read(new)
    assert [c["name"] for c in i1["columns"]] == V1 and [c["name"] for c in i2["columns"]] == V2
    assert all("credit_limit" not in r for r in r1) and len(r1) == 2
    assert [r["credit_limit"] for r in r2] == [Decimal("15000.5"), Decimal("15001.5"), Decimal("15002.5")]
    merged = [*r1, *r2]                                      # a caller that unions the two generations loses nothing
    assert len(merged) == 5 and {k for r in merged for k in r} == set(V2)
    assert {r["code"] for r in merged} == {f"POVU-C{i}" for i in range(3)}
    assert i1["metadata"]["dataset"] == i2["metadata"]["dataset"] == "customers"


def test_column_that_becomes_masked_changes_type_to_string_without_losing_the_value():
    plain = _file(_rows(1), V2)
    masked = _file(_rows(1), V2, masked=("credit_limit",))
    (a, ia), (b, ib) = pqs.read(plain), pqs.read(masked)
    types_a = {c["name"]: c["type"] for c in ia["columns"]}
    types_b = {c["name"]: c["type"] for c in ib["columns"]}
    assert types_a["credit_limit"].startswith("decimal128") and types_b["credit_limit"] == "string"
    assert a[0]["credit_limit"] == Decimal("15000.50") and Decimal(b[0]["credit_limit"]) == Decimal("15000.50")


def test_data_sync_reads_both_generations_to_the_same_json_safe_shape():
    rows = []
    for data in (_file(_rows(2, with_limit=False), V1), _file(_rows(2), V2), _file(_rows(2), V2, masked=("credit_limit",))):
        rows.extend(dss.parse_upload(base64.b64encode(data).decode(), "parquet"))
    json.dumps(rows)                                         # storable in the sync run's input
    assert len(rows) == 6
    assert all("credit_limit" not in r for r in rows[:2])
    assert {Decimal(r["credit_limit"]) for r in rows[2:]} == {Decimal("15000.50"), Decimal("15001.50")}
    assert len([r for r in rows[2:] if r["credit_limit"] is not None]) == 4
    assert all(isinstance(r["id"], str) and r["name"].startswith("POVU Duka") for r in rows)


def test_a_column_unknown_to_the_erp_table_is_refused_not_silently_dropped():
    with pytest.raises(KeyError):
        pqs.dataset_types("customers", [*V1, "column_added_by_the_warehouse"])
