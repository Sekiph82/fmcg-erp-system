"""M52 review finding DI-1: Snowflake result partitions are fetched (no DB, no network).

The SQL API returns the first partition inline and lists every partition in resultSetMetaData.partitionInfo; the others come from
GET /api/v2/statements/{handle}?partition=N. SnowflakeWriter.sql() concatenates them. The schema-drift check in _provision reads the
INFORMATION_SCHEMA result, so a column that sits in partition 1 must still be seen: a changed type there is refused, and an
unchanged one is not "added" a second time. A failing partition aborts the batch instead of returning half a result.
Synthetic POVU data only.
"""
import json
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from app.core import provider_http
from app.core.config import settings
from app.services import warehouse_cloud_writers as cw
from app.services import warehouse_export_service as wes
from tests.provider_sim.warehouse_app import new_key, pem, sf_config

BASE = "http://wh.test"
COLS = ["id", "code", "name", "channel", "payment_terms_days", "credit_limit", "tax_id", "is_active", "created_at", "updated_at"]


def _writer():
    t = SimpleNamespace(kind="SNOWFLAKE", config=sf_config(BASE), secret=wes.encrypt(json.dumps({"private_key": pem(new_key())})))
    return cw.SnowflakeWriter(t)


def _install(monkeypatch, handler):
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    monkeypatch.setattr(cw, "BACKOFF", 0)
    monkeypatch.setattr(cw, "POLL_INTERVAL", 0)
    provider_http.set_test_transport(httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _reset_transport():
    yield
    provider_http.set_test_transport(None)


def _server(partitions: list[list], seen: list, fail_partition: int | None = None):
    """Serve one result set split into `partitions` for the INFORMATION_SCHEMA query; any other statement succeeds with one row."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            sql = json.loads(request.content)["statement"]
            seen.append(("POST", sql.split(" (")[0][:40]))
            if sql.startswith("SELECT COLUMN_NAME, DATA_TYPE") or sql.startswith("SELECT BIG"):
                return httpx.Response(200, json={"data": partitions[0], "statementHandle": "h-cols", "code": "090001",
                                                 "resultSetMetaData": {"numRows": sum(len(p) for p in partitions), "format": "jsonv2",
                                                                       "partitionInfo": [{"rowCount": len(p)} for p in partitions]}})
            return httpx.Response(200, json={"data": [["ok"]], "statementHandle": "h-one", "code": "090001",
                                             "resultSetMetaData": {"numRows": 1, "partitionInfo": [{"rowCount": 1}]}})
        assert request.url.path.endswith("/api/v2/statements/h-cols")
        n = int(parse_qs(request.url.query.decode())["partition"][0])
        seen.append(("GET", n))
        if n == fail_partition:
            return httpx.Response(500, json={"message": "partition lost"})
        return httpx.Response(200, json={"data": partitions[n]})
    return handler


@pytest.mark.asyncio
async def test_sql_concatenates_all_partitions_in_order(monkeypatch):
    parts = [[[f"POVU AllClean 1 L {i}"] for i in range(0, 3)], [[f"POVU AllClean 5 L {i}"] for i in range(3, 5)], [["POVU Dish Gel 500 ml"]]]
    seen: list = []
    _install(monkeypatch, _server(parts, seen))
    res = await _writer().sql("SELECT BIG result")
    assert res["data"] == parts[0] + parts[1] + parts[2]
    assert [s for s in seen if s[0] == "GET"] == [("GET", 1), ("GET", 2)]      # partition 0 is inline, never refetched


@pytest.mark.asyncio
async def test_single_partition_result_needs_no_extra_request(monkeypatch):
    seen: list = []
    _install(monkeypatch, _server([[["only", "one"]]], seen))
    res = await _writer().sql("SELECT BIG result")
    assert res["data"] == [["only", "one"]] and not any(s[0] == "GET" for s in seen)


@pytest.mark.asyncio
async def test_a_failing_partition_aborts_instead_of_returning_half_a_result(monkeypatch):
    _install(monkeypatch, _server([[["a"]], [["b"]], [["c"]]], [], fail_partition=2))
    with pytest.raises(wes.ExportError, match="partition 2 of 3"):
        await _writer().sql("SELECT BIG result")


def _schema_rows(kinds: dict, wrong: dict | None = None) -> list[list]:
    return [[c.upper(), (wrong or {}).get(c) or cw.sf_type(kinds[c])[1]] for c in COLS]


@pytest.mark.asyncio
async def test_schema_check_sees_columns_that_live_in_a_later_partition(monkeypatch):
    kinds = cw.erp_types("customers", COLS)
    rows = _schema_rows(kinds)
    parts = [rows[:4], rows[4:7], rows[7:]]
    _install(monkeypatch, _server(parts, []))
    assert await _writer().upsert("customers", COLS, []) == []                  # nothing is "missing", so nothing is ALTERed

    wrong = _schema_rows(kinds, {"credit_limit": "TEXT"})                        # incompatible type, sits in partition 1
    seen: list = []
    _install(monkeypatch, _server([wrong[:4], wrong[4:7], wrong[7:]], seen))
    with pytest.raises(wes.ExportError, match="Schema drift refused.*credit_limit"):
        await _writer().upsert("customers", COLS, [])
    assert not any("MERGE" in str(s) or "INSERT" in str(s) for s in seen)       # refused before anything is written
