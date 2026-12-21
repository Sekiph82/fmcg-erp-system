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
                                       ("formula_release__with_version_digest", ("product", "source", "basis", "lines"))])   # 1.1.0
def test_release_digest_is_the_canonical_hash_and_bound_to_the_approval(name, keys):
    doc = json.loads((ROOT / "v1" / "fixtures" / "valid" / f"{name}.json").read_text(encoding="utf-8"))
    assert doc["content_sha256"] == _canon_sha({k: doc[k] for k in keys}) == doc["approval"]["content_sha256"]


def test_release_pin_matches_the_files():
    sys.path.insert(0, str(ROOT))
    import release
    pinned = json.loads((ROOT / "RELEASE.json").read_text(encoding="utf-8"))
    assert pinned["version"] == "1.9.0" and pinned["content_sha256"] == release.release_hash()
    previous = {p["version"]: p["content_sha256"] for p in pinned["previous"]}          # earlier pins stay referenced
    assert previous["1.0.0"] == "9ad4385e56a0bfb5c493df0d4faa6b1be1aa299f1abe89e66662ebd54942dad6"
    assert previous["1.1.0"] == "ad60eaa560a46a402b4176dcfe2f3d5f2eec3b6e26ec1769c651a189b6ef863c"
    assert previous["1.2.0"] == "e031a588e6ec0ffa5c11a3a072502b736c49c2ea55693c1ce6219b9fe478efc3"
    assert previous["1.2.1"] == "f43902fe5a61a8e2d93251eacbaf2ef2b3fe155091614d4261d1dbab406bc3bc"
    assert previous["1.3.0"] == "683ff8641514866e5267cd0c96d90e1c7f3657f06f07dafda56eea1987ab48a5"
    assert previous["1.4.0"] == "867fd5833a9ec1d95014134ac3567fe19e3086394fcbd98617c55c0d3daf90b6"
    assert previous["1.5.0"] == "d2995bc87a01092ae4203f42147627faf3407edc8686353c25e01c25361d2a11"
    assert previous["1.6.0"] == "45ffcb341de84586280cf4bc29d632424fe4276df158f8b2d9a85f4e88a17bd4"


def test_1_3_0_qc_payload_carries_no_verdict():   # the ERP decides pass/fail against the released tolerances
    props = SCHEMA["$defs"]["packaging_qc_result_payload"]["properties"]
    item = props["measurements"]["items"]["properties"]
    assert not {"verdict", "pass", "fail", "result", "passed"} & (set(props) | set(item))


@pytest.mark.parametrize("name", ["packaging_spec_release", "packaging_spec_release__designed_jerrycan",
                                  "packaging_spec_release__no_artifacts"])
def test_packaging_digest_covers_every_spec_defining_field(name):   # 1.2.0 rule (PackLab PL-0507)
    doc = json.loads((ROOT / "v1" / "fixtures" / "valid" / f"{name}.json").read_text(encoding="utf-8"))
    body = {k: v for k, v in doc.items() if k not in ("release_id", "released_at", "approval", "content_sha256")}
    body["artifacts"] = sorted(a["content_sha256"] for a in body.get("artifacts", []))
    assert doc["content_sha256"] == _canon_sha(body) == doc["approval"]["content_sha256"]
    changed = {**body, "empty_weight": {"value": "99", "unit": "g"}}                     # a weight change changes the digest
    assert _canon_sha(changed) != doc["content_sha256"]
    if not body["artifacts"]:   # 1.2.1: no artifacts -> "artifacts": [] is in the canonical JSON; omitting the key is not equivalent
        assert _canon_sha({k: v for k, v in body.items() if k != "artifacts"}) != doc["content_sha256"]


def test_1_0_0_payload_stays_valid_and_the_1_1_field_is_optional():
    v1 = json.loads((ROOT / "v1" / "fixtures" / "valid" / "formula_release.json").read_text(encoding="utf-8"))
    assert "version_content_sha256" not in v1["source"] and not list(_validator("formula_release").iter_errors(v1))
    bad = {**v1, "source": {**v1["source"], "version_content_sha256": "sha256:ABC"}}   # prefixed/uppercase digest refused
    assert list(_validator("formula_release").iter_errors(bad))
