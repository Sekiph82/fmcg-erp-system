"""M45.S01.T020 incremental export of CRM/ERP datasets to object storage and a PostgreSQL warehouse.

Targets: LOCAL_DIR (files), S3 (any S3-compatible store, e.g. MinIO, through the signed m51_s3 client), POSTGRES (upsert into a
warehouse schema), SNOWFLAKE (SQL API v2) and BIGQUERY (REST v2) through warehouse_cloud_writers (M48.S01.T007/T008);
those two are NOT_CONFIGURED only while their credential is missing.
Formats: CSV, JSON Lines and typed Parquet (pyarrow, M50.S01.T010; see parquet_service).

- Incremental: rows with (updated_at, id) after the job's watermark, in batches; the watermark moves after every
  successfully written batch, so a failed run resumes where it stopped without gaps or duplicates.
- Deletes: ids seen last run but gone now are written as a `_deletes` file / deleted from the warehouse table.
- Schema: each file carries a manifest with the column list; a new column is added to the warehouse table
  (ALTER TABLE ADD COLUMN IF NOT EXISTS) and reported as a schema change.
- Privacy: only allow-listed columns per dataset; fields classified sensitive (T017) are always masked in exports.
- Egress: PROVIDER_EGRESS=off blocks everything; =local allows only local hosts (e.g. MinIO on localhost).
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.warehouse_export import ExportJob, ExportRun, ExportTarget

DATASETS: dict[str, dict] = {
    "customers": {"table": "customers", "entity": "customer",
                  "columns": ["id", "code", "name", "channel", "city", "country", "region", "segment", "currency",
                              "payment_terms_days", "credit_limit", "tax_id", "is_active", "created_at", "updated_at"]},
    "sales_orders": {"table": "sales_orders", "columns": ["id", "order_no", "customer_id", "order_date", "status", "currency",
                                                          "payment_status", "source", "created_at", "updated_at"]},
    "invoices": {"table": "invoices", "columns": ["id", "invoice_no", "so_id", "customer_id", "invoice_date", "due_date", "status",
                                                  "currency", "subtotal", "tax_amount", "total_amount", "paid_amount", "created_at", "updated_at"]},
    "products": {"table": "products", "columns": ["id", "sku", "name", "category", "uom", "is_active", "created_at", "updated_at"]},
    "crm_records": {"table": "crm_records", "columns": ["id", "record_type", "company_name", "status", "stage_id", "expected_revenue",
                                                        "probability_pct", "expected_close_date", "assigned_customer_id", "created_at", "updated_at"]},
}
# M60.G4 (YENI-3): the read targets of the data sync are also warehouse datasets. Same rules as above: allow-listed columns, ids not
# natural keys of other tables, every table is company-scoped (row-level security), nothing personal: no employees (none by default),
# no staff names or contact e-mails/phones. Snowflake/BigQuery stay NOT_CONFIGURED/SIMULATED until the live switch and an independent
# approval exist; the S3 writer (own MinIO or any S3-compatible store) and LOCAL_DIR/POSTGRES work for all of them.
_TS = ["created_at", "updated_at"]
DATASETS.update({
    "supplier_prices": {"table": "supplier_item_prices", "columns": ["id", "supplier_id", "material_id", "unit_price", "currency", "uom", "moq", "pack_size",
                                                                     "lead_time_days", "contract_no", "is_active", "valid_from", "valid_to", *_TS]},
    "recipes": {"table": "recipes", "columns": ["id", "product_id", "version", "name", "status", "is_active", "valid_from", "valid_to", "bom_id", *_TS]},
    "recipe_items": {"table": "recipe_items", "columns": ["id", "recipe_id", "material_id", "line_no", "quantity", "unit", "loss_percentage", "is_optional",
                                                          "alternative_group", *_TS]},
    "boms": {"table": "advanced_boms", "columns": ["id", "bom_code", "bom_name", "bom_type", "product_id", "base_qty", "base_uom", "expected_process_yield_pct",
                                                   "version_no", "revision_no", "is_default", "lifecycle", "effective_from", "effective_to",
                                                   "standard_batch_cost", "standard_cost_per_uom", *_TS]},
    "bom_lines": {"table": "advanced_bom_lines", "columns": ["id", "bom_id", "line_no", "component_type", "item_type", "item_id", "item_code", "item_name",
                                                              "required_qty", "required_uom", "basis_type", "wastage_pct", "process_loss_pct", "is_optional",
                                                              "qc_required", "critical_component", "unit_cost", *_TS]},
    "production_orders": {"table": "production_orders", "columns": ["id", "order_no", "product_id", "recipe_id", "bom_id", "planned_quantity", "actual_quantity",
                                                                    "uom", "status", "batch_no", "target_warehouse_id", "source_warehouse_id", "scheduled_start",
                                                                    "scheduled_end", "actual_start", "actual_end", "total_material_cost", "total_labor_cost",
                                                                    "total_machine_cost", "total_energy_cost", "total_cost", "cost_per_unit", *_TS]},
    "machines": {"table": "machines", "columns": ["id", "machine_code", "machine_name", "machine_type", "machine_family", "work_center_id", "manufacturer",
                                                  "model_no", "serial_no", "commission_date", "status", "rated_capacity_per_hour", "capacity_uom",
                                                  "hourly_cost_rate", "active_flag", *_TS]},
    "maintenance_orders": {"table": "pm_work_orders", "columns": ["id", "wo_no", "plan_id", "scheduled_date", "status", "started_at", "completed_at",
                                                                   "actual_duration_minutes", *_TS]},
    "qc_specs": {"table": "qc_specifications", "columns": ["id", "spec_code", "version", "name", "scope_type", "product_id", "material_id", "process_stage",
                                                           "status", "effective_from", "effective_to", *_TS]},
    "qc_inspections": {"table": "qc_inspections", "columns": ["id", "inspection_no", "qc_type", "status", "production_order_id", "lot_id", "supplier_id",
                                                              "material_id", "product_id", "warehouse_id", "lot_number", "batch_no", "inspection_date",
                                                              "decision", "decided_at", "is_mandatory", "hold_flag", "quarantine_applied", *_TS]},
    "qc_results": {"table": "qc_test_results", "columns": ["id", "inspection_id", "parameter_name", "parameter_type", "unit", "numeric_value", "text_value",
                                                           "boolean_value", "min_spec", "max_spec", "is_passed", "is_critical", *_TS]},
    "warehouses": {"table": "warehouses", "columns": ["id", "code", "name", "warehouse_type", "city", "country", "capacity_sqm", "is_active", *_TS]},
    "warehouse_zones": {"table": "warehouse_zones", "columns": ["id", "warehouse_id", "code", "name", "zone_type", "is_active", *_TS]},
    "storage_locations": {"table": "storage_locations", "columns": ["id", "zone_id", "code", "name", "barcode", "location_type", "max_weight_kg",
                                                                    "max_volume_m3", "is_active", "is_blocked", *_TS]},
    "lots": {"table": "lots", "columns": ["id", "lot_number", "batch_number", "manufacture_date", "expiry_date", "is_quarantine", "product_id",
                                          "material_id", "supplier_id", *_TS]},
    "serial_numbers": {"table": "serial_numbers", "columns": ["id", "serial_no", "product_id", "lot_id", "warehouse_id", "status", "warranty_expiry", *_TS]},
    "shipments": {"table": "shipments", "columns": ["id", "shipment_no", "so_id", "warehouse_id", "status", "scheduled_date", "dispatched_date", "carrier",
                                                    "tracking_number", *_TS]},
    "distributors": {"table": "distributors", "columns": ["id", "code", "name", "city", "region", "credit_limit", "payment_terms_days", "currency", "status",
                                                          "warehouse_id", *_TS]},
    "utility_readings": {"table": "utility_readings", "columns": ["id", "reading_no", "device_id", "asset_id", "reading_datetime", "raw_value", "adjusted_value",
                                                                  "unit_of_measure", "cumulative_value", "interval_consumption", "is_anomaly", "quality",
                                                                  "validated_status", *_TS]},
    "utility_devices": {"table": "utility_devices", "columns": ["id", "device_code", "name", "device_type", "utility_type", "asset_id", "location",
                                                                "unit_of_measure", "is_active", *_TS]},
})
BATCH = 1000
CLOUD_KINDS = {"SNOWFLAKE": "Snowflake needs the loader user's key-pair private key (PEM).",
               "BIGQUERY": "BigQuery needs a service-account key (JSON)."}


class ExportError(Exception):
    pass


class ConnectorDisabled(ExportError):
    """Snowflake / BigQuery are off by default; an integrations administrator must switch them on (code connector_disabled)."""
    code = "connector_disabled"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cipher():
    from cryptography.fernet import Fernet
    key = hashlib.sha256(b"fmcg-erp:dw-target:v1\0" + settings.SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(v: Optional[str]) -> Optional[str]:
    return _cipher().encrypt(v.encode()).decode() if v else None


def decrypt(v: Optional[str]) -> Optional[str]:
    return _cipher().decrypt(v.encode()).decode() if v else None


def check_host(url: str) -> None:
    from app.core.provider_http import EgressBlocked, _is_local_host, egress_mode
    mode, host = egress_mode(), urlsplit(url).hostname or ""
    if mode == "off":
        raise EgressBlocked("Exports to external systems are switched off (PROVIDER_EGRESS=off).")
    if mode == "local" and not _is_local_host(host):
        raise EgressBlocked(f"Only local targets are allowed here; refused {host}.")


def _cell(v: Any) -> Any:
    if isinstance(v, (datetime,)):
        return v.isoformat()
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, (Decimal, uuid.UUID)):
        return str(v)
    if hasattr(v, "value"):
        return v.value
    return v


def serialize(rows: list[dict], cols: list[str], fmt: str, table: Optional[str] = None, masked: tuple = ()) -> bytes:
    if fmt == "parquet":
        from app.services import parquet_service as pqs
        return pqs.write(rows, pqs.dataset_types(table, cols, masked), {"dataset": table, "exported_at": _now().isoformat(),
                                                                          "masked": ",".join(sorted(masked))})
    if fmt == "jsonl":
        return "".join(json.dumps({c: _cell(r.get(c)) for c in cols}, ensure_ascii=False) + "\n" for r in rows).encode()
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    for r in rows:
        w.writerow({c: _cell(r.get(c)) for c in cols})
    return buf.getvalue().encode()


# ── target writers ───────────────────────────────────────────────────────────

class Writer:
    def __init__(self, target: ExportTarget):
        self.t = target

    async def put(self, key: str, data: bytes) -> str: ...
    async def upsert(self, dataset: str, cols: list[str], rows: list[dict]) -> list[str]: return []
    async def delete(self, dataset: str, ids: list[str]) -> None: ...


class LocalDirWriter(Writer):
    async def put(self, key, data):
        root = Path(self.t.config["dir"]).resolve()
        p = (root / key).resolve()
        if root not in p.parents:
            raise ExportError("Bad file key.")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return str(p)


class S3Writer(Writer):
    """M52 remediation M5: our own signed S3 client (no boto3): every request goes through provider_client, which enforces the egress rules."""

    def _client(self):
        from app.core.config import settings
        from app.services.m51_s3 import S3Client
        check_host(self.t.config["endpoint_url"])
        return S3Client(self.t.config["endpoint_url"], self.t.config["bucket"], self.t.config.get("access_key"), decrypt(self.t.secret),
                        region=self.t.config.get("region") or "us-east-1", retries=2,
                        allow_private=bool(getattr(settings, "M51_S3_ALLOW_PRIVATE", False)))

    async def put(self, key, data):
        prefix = (self.t.config.get("prefix") or "").strip("/")
        full = f"{prefix}/{key}" if prefix else key
        await self._client().put(full, data)
        return f"s3://{self.t.config['bucket']}/{full}"


class PostgresWriter(Writer):
    async def _conn(self):
        import asyncpg
        dsn = decrypt(self.t.secret) or ""
        if "?" in dsn:
            raise ExportError("Connection URLs with query parameters are not accepted (they can redirect the host).")
        check_host(dsn.replace("postgresql+asyncpg://", "postgresql://"))
        return await asyncpg.connect(dsn.replace("postgresql+asyncpg://", "postgresql://"))

    def _schema(self) -> str:
        s = self.t.config.get("schema") or "erp_export"
        if not s.replace("_", "").isalnum():
            raise ExportError("Bad schema name.")
        return s

    async def put(self, key, data):
        return ""            # the warehouse gets rows, not files

    async def upsert(self, dataset, cols, rows):
        conn = await self._conn()
        s, added = self._schema(), []
        try:
            await conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{s}"')
            await conn.execute(f'CREATE TABLE IF NOT EXISTS "{s}"."{dataset}" (id text PRIMARY KEY, _loaded_at timestamptz)')
            have = {r["column_name"] for r in await conn.fetch(
                "SELECT column_name FROM information_schema.columns WHERE table_schema=$1 AND table_name=$2", s, dataset)}
            for c in cols:
                if c not in have:
                    await conn.execute(f'ALTER TABLE "{s}"."{dataset}" ADD COLUMN IF NOT EXISTS "{c}" text')
                    added.append(c)
            names = ", ".join(f'"{c}"' for c in cols)
            ph = ", ".join(f"${i + 1}" for i in range(len(cols)))
            upd = ", ".join(f'"{c}"=EXCLUDED."{c}"' for c in cols if c != "id")
            sql = (f'INSERT INTO "{s}"."{dataset}" ({names}, _loaded_at) VALUES ({ph}, now()) '
                   f'ON CONFLICT (id) DO UPDATE SET {upd}, _loaded_at=now()')
            await conn.executemany(sql, [[None if r.get(c) is None else str(_cell(r.get(c))) for c in cols] for r in rows])
        finally:
            await conn.close()
        return [a for a in added if a != "id"]

    async def delete(self, dataset, ids):
        conn = await self._conn()
        try:
            await conn.execute(f'DELETE FROM "{self._schema()}"."{dataset}" WHERE id = ANY($1::text[])', ids)
        finally:
            await conn.close()


def writer(t: ExportTarget) -> Writer:
    if t.kind in CLOUD_KINDS:
        from app.services import connector_enablement as ce
        if not ce.is_enabled("WAREHOUSE_EXPORT_CLOUD"):
            raise ConnectorDisabled(ce.MESSAGE)
        if not getattr(t, "secret", None):
            raise ExportError(f"NOT_CONFIGURED: {CLOUD_KINDS[t.kind]}")
        from app.services import warehouse_cloud_writers as cw
        mode = cw._live_gate(t)
        w = (cw.SnowflakeWriter if t.kind == "SNOWFLAKE" else cw.BigQueryWriter)(t)
        w.mode = mode
        return w
    return {"LOCAL_DIR": LocalDirWriter, "S3": S3Writer, "POSTGRES": PostgresWriter}[t.kind](t)


# ── run ──────────────────────────────────────────────────────────────────────

async def run_job(db: AsyncSession, job: ExportJob, fail_after_batches: Optional[int] = None) -> ExportRun:
    """One incremental run. `fail_after_batches` simulates an outage (tests)."""
    from app.services import sensitive_service as sens
    await db.refresh(job)                     # callers may hold an expired instance
    # M52.S01.T003: the session-level lock lives on its OWN connection. The work session commits several times, and each commit
    # hands its connection back to the pool, so locking and unlocking through it could hit two different backends (lock leak).
    from app.db.session import engine
    async with engine.connect() as lock_conn:
        got = (await lock_conn.execute(text("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": f"dw:{job.id}"})).scalar()
        if not got:                           # another worker is exporting this job right now
            await lock_conn.rollback()
            return ExportRun(job_id=job.id, status="SKIPPED", error="Another run of this job is in progress.")
        try:
            return await _run_job_locked(db, job, fail_after_batches)
        finally:
            await lock_conn.execute(text("SELECT pg_advisory_unlock(hashtext(:k))"), {"k": f"dw:{job.id}"})
            await lock_conn.rollback()


async def _run_job_locked(db: AsyncSession, job: ExportJob, fail_after_batches: Optional[int]) -> ExportRun:
    from app.services import sensitive_service as sens
    spec = DATASETS[job.dataset]
    target = await db.get(ExportTarget, job.target_id)
    run = ExportRun(job_id=job.id)
    db.add(run)
    await db.commit()                         # the run is recorded even if the target fails at once
    run_id, job_id = run.id, job.id
    try:
        w = writer(target)
        run.mode = getattr(w, "mode", None)      # SIMULATED (local simulator) or LIVE, cloud targets only
        if job.file_format not in ("csv", "jsonl", "parquet"):
            raise ExportError(f"Unknown file format {job.file_format!r}.")
        cols = list(spec["columns"])
        masked = (await sens.policy(db)).get(spec.get("entity", ""), set()) if spec.get("entity") else set()
        change = {"added": [c for c in cols if job.schema_cols and c not in job.schema_cols],
                  "removed": [c for c in (job.schema_cols or []) if c not in cols]}
        stamp = _now().strftime("%Y%m%dT%H%M%S")
        batches = 0
        while True:
            where = ""
            params: dict = {"lim": BATCH}
            if job.watermark is not None:
                where = "WHERE (updated_at > :wm OR (updated_at = :wm AND id::text > :wid))"
                params.update(wm=job.watermark, wid=job.watermark_id or "")
            rows = [dict(r) for r in (await db.execute(text(
                f'SELECT {", ".join(chr(34) + c + chr(34) for c in cols)} FROM "{spec["table"]}" {where} '
                f'ORDER BY updated_at, id::text LIMIT :lim'), params)).mappings()]
            if not rows:
                break
            if fail_after_batches is not None and batches >= fail_after_batches:
                raise ExportError("Simulated target outage.")
            for r in rows:
                for f in masked:
                    if f in r:
                        r[f] = sens.mask(r[f] if isinstance(r[f], str) else None)
            key = f"{job.dataset}/{stamp}-{run.id.hex[:8]}-part{batches:04d}.{job.file_format}"
            loc = await w.put(key, serialize(rows, cols, job.file_format, spec["table"], tuple(masked)))
            added = await w.upsert(job.dataset, cols, rows)
            if added and job.schema_cols:
                change["added"] = sorted(set(change["added"]) | set(added))
            if loc:
                await w.put(key + ".manifest.json", json.dumps({"dataset": job.dataset, "columns": cols, "rows": len(rows),
                                                                 "masked": sorted(masked)}).encode())
                run.files = [*run.files, loc]
            job.watermark, job.watermark_id = rows[-1]["updated_at"], str(rows[-1]["id"])
            run.rows += len(rows)
            batches += 1
            await db.commit()                 # watermark after each written batch: resume without gaps
        current = {str(i) for i in (await db.execute(text(f'SELECT id::text FROM "{spec["table"]}"'))).scalars()}
        gone = sorted(set(job.known_ids or []) - current)
        if gone:
            await w.put(f"{job.dataset}/{stamp}-{run.id.hex[:8]}-_deletes.json", json.dumps({"deleted_ids": gone}).encode())
            await w.delete(job.dataset, gone)
            run.deleted = len(gone)
        job.known_ids = sorted(current)[:200000]   # ponytail: id set kept in the job row; move to a table past ~200k rows
        job.schema_cols = cols
        run.schema_change = change if (change["added"] or change["removed"]) else None
        run.status, run.finished_at = "DONE", _now()
    except Exception as e:
        await db.rollback()                   # earlier batches stay committed together with their watermark
        run, job = await db.get(ExportRun, run_id), await db.get(ExportJob, job_id)
        run.status, run.error, run.finished_at = "FAILED", f"{type(e).__name__}: {e}"[:500], _now()
    if job.every_minutes:
        from datetime import timedelta
        job.next_run_at = _now() + timedelta(minutes=job.every_minutes)
    await db.commit()
    await db.refresh(run)                     # after a rollback some attributes were expired: load them for callers
    return run


async def tick(db: AsyncSession) -> int:
    n = 0
    for job in (await db.execute(select(ExportJob).where(ExportJob.active.is_(True), ExportJob.every_minutes.is_not(None),
                                                         or_(ExportJob.next_run_at.is_(None), ExportJob.next_run_at <= _now()))
                                 .limit(5))).scalars().all():
        await run_job(db, job)
        n += 1
    return n
