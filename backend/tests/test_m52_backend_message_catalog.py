"""M52 gate R-A4: every literal backend refusal text has a Kiswahili and a Turkish entry (no DB needed).

The inventory (backend/scripts/backend_message_inventory.py) reads backend/app with the AST: HTTPException details,
forbidden_detail(), and the first argument of `raise <X>Error(...)`. Dynamic f-strings are catalogue keys with {name}
placeholders, matched by txApi() in frontend/src/lib/i18n/core.ts. Add a new refusal text -> add it to
frontend/src/lib/i18n/messages/backend_messages.json (en, sw, tr) or this test names it.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backend_message_inventory as inv  # noqa: E402

PH = re.compile(r"\{\w+\}")


def _placeholders(s: str) -> list[str]:
    return sorted(PH.findall(s))


def test_every_backend_text_is_in_the_catalogue():
    cat = inv.catalog()
    missing = sorted(k for k in inv.inventory() if k not in cat["en"])
    assert not missing, f"{len(missing)} backend texts have no catalogue entry, e.g. {missing[:5]}"


def test_catalogue_has_sw_and_tr_for_every_key_with_the_same_placeholders():
    cat = inv.catalog()
    assert set(cat["en"]) == set(cat["sw"]) == set(cat["tr"])
    bad = [k for k in cat["en"] for loc in ("sw", "tr") if not cat[loc][k].strip() or _placeholders(k) != _placeholders(cat[loc][k])]
    assert not bad, f"empty or placeholder-mismatched translations: {bad[:5]}"


def test_a_dynamic_message_is_matched_by_its_pattern():
    # Mirrors the matcher in core.ts: placeholders -> lazy groups, anchored.
    key = "Cannot process payroll for {employee_name}. Missing: {missing}."
    assert key in inv.catalog()["en"]
    rx = re.compile("^" + PH.sub("(.+?)", re.escape(key).replace("\\{", "{").replace("\\}", "}")) + "$")
    assert rx.match("Cannot process payroll for Asha Mwangi. Missing: KRA PIN, NSSF number.")


def test_no_pattern_key_is_only_a_placeholder():
    assert not [k for k in inv.catalog()["en"] if PH.fullmatch(k.strip())]
