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


@pytest.mark.parametrize("name", MODULES)
def test_reference_has_no_process_counter_and_does_not_repeat(name):
    mod = importlib.import_module(f"app.api.v1.endpoints.{name}")
    fn, args, pattern = MODULES[name]
    assert not [v for v in vars(mod) if v.startswith("_SEQ")], "a module-level counter is back"
    refs = {getattr(mod, fn)(*args) for _ in range(2000)}
    assert len(refs) == 2000
    assert all(re.fullmatch(pattern, r) for r in refs)
    importlib.reload(mod)                                   # a "restart" does not start the series again
    assert getattr(mod, fn)(*args) not in refs
