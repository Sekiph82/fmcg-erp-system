"""M60 INT-146: a 100,000-row inbound sync (needs M60_DB=1, disposable PostgreSQL). Synthetic POVU outlets only.

Creates 100,000 customers through run_in, runs the same snapshot again (all unchanged), then a snapshot where 1,000 rows
changed and 1,000 vanished (deactivated), and writes wall time, rows per second and peak process memory to
coordination/milestones/M60/evidence/g3_sync_engine/int146_scale.json. M60_SCALE_ROWS lowers the size for a smoke run.
"""
import json
import os
import sys
import time
import uuid
from pathlib import Path

import pytest

from app.services import data_sync_service as dss

DB = pytest.mark.skipif(os.environ.get("M60_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
ROWS = int(os.environ.get("M60_SCALE_ROWS", "100000"))
EVIDENCE = Path(__file__).resolve().parents[2] / "coordination" / "milestones" / "M60" / "evidence" / "g3_sync_engine"
MAP = [{"target": "code", "source": "Code", "transforms": ["trim", "upper"]}, {"target": "name", "source": "Name", "transforms": ["trim"]},
       {"target": "city", "source": "City"}, {"target": "credit_limit", "source": "Limit", "transforms": ["number"]}]


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M60_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _peak_mb() -> float:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        return round(pmc.PeakWorkingSetSize / 1048576, 1)
    import resource
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


@DB
@pytest.mark.asyncio
async def test_int146_hundred_thousand_row_inbound_sync():
    from sqlalchemy import func, select
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition
    from app.models.sales import Customer
    s = uuid.uuid4().hex[:4].upper()
    n = ROWS
    rows = [{"Code": f"G3X{s}-{i:06d}", "Name": f"POVU Outlet {i}", "City": "Nairobi", "Limit": str(100 + i % 50)} for i in range(n)]
    changed, vanished = n // 100, n // 100
    rows2 = [dict(r, Limit="999") if i < changed else r for i, r in enumerate(rows)][: n - vanished]
    out: dict = {"rows": n, "python": sys.version.split()[0], "note": "single process, local PostgreSQL in Docker, laptop"}
    async with AsyncSessionLocal() as db:
        sync = SyncDefinition(name=f"G3 scale {s}", source_kind="UPLOAD", target="customers", key_field="code", mapping=MAP,
                              conflict_rule="source_wins", delete_mode="deactivate", history=[])
        db.add(sync)
        await db.commit()
        for label, data, kw in (("create_all", rows, {}), ("rerun_unchanged", rows, {}), ("change_and_vanish", rows2, {})):
            t0 = time.perf_counter()
            run = await dss.run_in(db, sync, data, dry_run=False, user="t")
            await db.commit()
            dt = time.perf_counter() - t0
            out[label] = {"seconds": round(dt, 1), "rows_per_second": round(len(data) / dt), "counts": run.counts, "status": run.status,
                          "peak_rss_mb_so_far": _peak_mb(), "input_stored": {"rows": run.input_rows, "inline": len(run.input), "truncated": run.input_truncated}}
        c = out["create_all"]["counts"]
        assert c["create"] == n and c["error"] == 0 and out["create_all"]["status"] == "SUCCESS"
        assert out["rerun_unchanged"]["counts"]["unchanged"] == n and out["rerun_unchanged"]["counts"]["update"] == 0
        cv = out["change_and_vanish"]["counts"]
        assert cv["update"] == changed and cv["delete"] == vanished and cv["unchanged"] == n - vanished - changed
        total = (await db.execute(select(func.count()).select_from(Customer).where(Customer.code.like(f"G3X{s}-%")))).scalar_one()
        off = (await db.execute(select(func.count()).select_from(Customer).where(Customer.code.like(f"G3X{s}-%"), Customer.is_active.is_(False)))).scalar_one()
        assert total == n and off == vanished
        out["peak_rss_mb"] = _peak_mb()
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / ("int146_scale.json" if n >= 100000 else f"int146_scale_smoke_{n}.json")).write_text(json.dumps(out, indent=1), encoding="utf-8")
