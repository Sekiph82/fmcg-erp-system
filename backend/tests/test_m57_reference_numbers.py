"""M57.S01.T005 (audit D8): document references no longer come from a per-process counter (no DB needed).

The counter restarted at 0001 after every restart and was shared by nobody across workers, so a second worker or a restart produced a
reference that already existed and the insert failed on the unique key. References now carry a random 32-bit suffix.
"""
import importlib
import re

import pytest

MODULES = {
    "market_intelligence": ("_ref", (), r"OBS-\d{8}-[0-9A-F]{8}"),
    "brand_assets": ("_ref", (), r"DA-\d{8}-[0-9A-F]{8}"),
    "regulatory_certs": ("_ref", (), r"CERT-\d{6}-[0-9A-F]{8}"),
    "copacking": ("_ref", ("CPC",), r"CPC-\d{8}-[0-9A-F]{8}"),
    "containers": ("_gen_ref", ("ISS",), r"ISS-\d{8}-[0-9A-F]{8}"),
}


# BIRTHDAY: 2000 draws of a random 32-bit suffix collide once with p ~ 4.7e-4, so with ~40 generators an exact "2000 distinct" failed
# about one full run in fifty without any defect. Two or more collisions (p ~ 1e-7) still mean a range far below 32 bits.


@pytest.mark.parametrize("name", MODULES)
def test_reference_has_no_process_counter_and_does_not_repeat(name):
    mod = importlib.import_module(f"app.api.v1.endpoints.{name}")
    fn, args, pattern = MODULES[name]
    assert not [v for v in vars(mod) if v.startswith("_SEQ")], "a module-level counter is back"
    refs = {getattr(mod, fn)(*args) for _ in range(2000)}
    assert len(refs) >= 1999    # a random 32-bit suffix: see BIRTHDAY below
    assert all(re.fullmatch(pattern, r) for r in refs)
    importlib.reload(mod)                                   # a "restart" does not start the series again
    assert getattr(mod, fn)(*args) not in refs


# M57.S01.T005b (M52 finding: NPD project create answered 500 on ix_npd_projects_project_code): 4-5 digit random suffixes per
# day/month collide within one bulk import or a busy month. Every reference generator now uses a 32-bit random suffix.
from datetime import date, datetime  # noqa: E402
from pathlib import Path  # noqa: E402

H = "[0-9A-F]{8}"
D = datetime(2026, 12, 1, 8, 30)
GENERATORS = {
    "api.v1.endpoints.npd_workflow:_counter": ((), rf"NPD-\d{{6}}-{H}"),
    "crud.boiler:_gen_record_no": ((D,), rf"BLR-20261201-{H}"),
    "crud.chemical_treatment:_gen_record_no": ((D,), rf"CTX-20261201-{H}"),
    "crud.chemical_treatment:_gen_chem_code": (("POVU caustic soda",), rf"CHM-POVUCA-{H}"),
    "crud.compressor:_gen_record_no": ((D,), rf"CPR-20261201-{H}"),
    "crud.machine_utility:_gen_record_no": ((date(2026, 12, 1),), rf"MCR-20261201-{H}"),
    "crud.soft_water:_gen_record_no": ((D,), rf"SW-20261201-{H}"),
    "crud.solar:_gen_record_no": ((D,), rf"SOL-20261201-{H}"),
    "crud.wastewater:_gen_record_no": ((D,), rf"WWT-20261201-{H}"),
    "services.contracts_service:_gen_code": ((), rf"CT-\d{{6}}-{H}"),
    "services.recall_service:_gen_recall_no": (("mock_recall",), rf"MOCK-\d{{8}}-{H}"),
    "services.shelf_life_service:_gen_retest_number": ((), rf"RTT-\d{{8}}-{H}"),
    "services.utility_reading_service:_generate_reading_no": ((), rf"RDG-\d{{13}}-{H}"),
    "services.utility_transaction_service:_generate_tx_no": ((date(2026, 12, 1),), rf"TX-20261201-{H}"),
    "services.van_sales_service:_gen_txn_no": (("VS",), rf"VS-\d{{14}}-{H}"),
    "services.van_sales_service:_gen_receipt_no": ((), rf"RCP-\d{{8}}-{H}"),
}


@pytest.mark.parametrize("target", GENERATORS)
def test_every_reference_generator_has_a_32_bit_suffix(target):
    path, fn = target.split(":")
    mod = importlib.import_module(f"app.{path}")
    args, pattern = GENERATORS[target]
    assert not [v for v in vars(mod) if v.startswith("_SEQ")], "a module-level counter is back"
    refs = {getattr(mod, fn)(*args) for _ in range(2000)}
    assert len(refs) >= 1999    # a random 32-bit suffix: see BIRTHDAY below
    assert all(re.fullmatch(pattern, r) for r in refs), next(iter(refs))


def test_no_small_range_random_reference_is_left():
    """Inline generators (14 bulk-import loops, compressor transactions) are covered by this scan: randint stays only where it is
    not a reference (seed data, the bank-feed simulator, the audience-sync session id)."""
    app = Path(__file__).resolve().parents[1] / "app"
    allowed = {"db/seed_utilities.py", "services/bank_api_service.py", "services/audience_sync_adapters.py"}
    left = [str(p.relative_to(app)).replace("\\", "/") for p in app.rglob("*.py") if "randint(" in p.read_text(encoding="utf-8")]
    assert sorted(set(left) - allowed) == []
