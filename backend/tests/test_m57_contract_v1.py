"""M57.S02.T002: the published POVU contract v1 is self-consistent (no DB needed).

Every golden fixture validates against its $defs entry, every negative fixture is refused, the release digests embedded in the
formula and packaging fixtures are the real canonical SHA-256 of their content, and RELEASE.json pins the current files.
"""
import hashlib
import json
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[2] / "contracts"
SCHEMA = json.loads((ROOT / "v1" / "povu-contract.schema.json").read_text(encoding="utf-8"))
REGISTRY = Registry().with_resource(SCHEMA["$id"], Resource.from_contents(SCHEMA))
VALID = sorted((ROOT / "v1" / "fixtures" / "valid").glob("*.json"))
INVALID = sorted((ROOT / "v1" / "fixtures" / "invalid").glob("*.json"))


def _validator(defn):
    return Draft202012Validator({"$ref": f"{SCHEMA['$id']}#/$defs/{defn}"}, registry=REGISTRY)


def test_schema_is_valid_draft_2020_12():
    Draft202012Validator.check_schema(SCHEMA)
    assert len(VALID) >= 12 and len(INVALID) >= 6


@pytest.mark.parametrize("path", VALID, ids=lambda p: p.stem)
def test_golden_fixture_validates(path):
    errors = list(_validator(path.stem.split("__")[0]).iter_errors(json.loads(path.read_text(encoding="utf-8"))))   # <def>__<variant>.json
    assert not errors, [e.message for e in errors]


@pytest.mark.parametrize("path", INVALID, ids=lambda p: p.stem)
def test_negative_fixture_is_refused(path):
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert list(_validator(doc["$def"]).iter_errors(doc["document"])), f"{path.stem} should be invalid"


def _canon_sha(o):
    return hashlib.sha256(json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


@pytest.mark.parametrize("name,keys", [("formula_release", ("product", "source", "basis", "lines")),
                                       ("formula_release__with_version_digest", ("product", "source", "basis", "lines")),   # 1.1.0
                                       ("packaging_spec_release", ("packaging_item", "source", "family", "dimensions"))])
def test_release_digest_is_the_canonical_hash_and_bound_to_the_approval(name, keys):
    doc = json.loads((ROOT / "v1" / "fixtures" / "valid" / f"{name}.json").read_text(encoding="utf-8"))
    assert doc["content_sha256"] == _canon_sha({k: doc[k] for k in keys}) == doc["approval"]["content_sha256"]


def test_release_pin_matches_the_files():
    sys.path.insert(0, str(ROOT))
    import release
    pinned = json.loads((ROOT / "RELEASE.json").read_text(encoding="utf-8"))
    assert pinned["version"] == "1.1.0" and pinned["content_sha256"] == release.release_hash()
    assert pinned["previous"][0]["version"] == "1.0.0"                                # the 1.0.0 pin stays referenced
    assert pinned["previous"][0]["content_sha256"] == "9ad4385e56a0bfb5c493df0d4faa6b1be1aa299f1abe89e66662ebd54942dad6"


def test_1_0_0_payload_stays_valid_and_the_1_1_field_is_optional():
    v1 = json.loads((ROOT / "v1" / "fixtures" / "valid" / "formula_release.json").read_text(encoding="utf-8"))
    assert "version_content_sha256" not in v1["source"] and not list(_validator("formula_release").iter_errors(v1))
    bad = {**v1, "source": {**v1["source"], "version_content_sha256": "sha256:ABC"}}   # prefixed/uppercase digest refused
    assert list(_validator("formula_release").iter_errors(bad))
