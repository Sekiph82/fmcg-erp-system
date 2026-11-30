"""M57.S03 shared checks for specialist payloads: contract-schema validation and canonical digests (ERP lead contract v1).

The schema is the released contracts/v1/povu-contract.schema.json (CONTRACT_SCHEMA_PATH, default: the repository copy). A missing
schema fails closed (503): an import is never accepted unchecked.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException

from app.core.config import settings

_DEFAULT = Path(__file__).resolve().parents[3] / "contracts" / "v1" / "povu-contract.schema.json"


@lru_cache(maxsize=1)
def _schema() -> dict:
    path = Path(getattr(settings, "CONTRACT_SCHEMA_PATH", "") or _DEFAULT)
    if not path.is_file():
        raise HTTPException(503, detail="The integration contract schema is not installed on this server.")
    return json.loads(path.read_text(encoding="utf-8"))


def validate(defn: str, doc: dict) -> None:
    """422 with the contract's error list when `doc` is not a valid `$defs/<defn>`."""
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
    schema = _schema()
    registry = Registry().with_resource(schema["$id"], Resource.from_contents(schema))
    errors = sorted(Draft202012Validator({"$ref": f"{schema['$id']}#/$defs/{defn}"}, registry=registry).iter_errors(doc),
                    key=lambda e: list(e.absolute_path))
    if errors:
        raise HTTPException(422, detail={"code": "contract_validation_failed",
                                         "message": "The payload does not match the integration contract.",
                                         "errors": [{"path": "/".join(str(p) for p in e.absolute_path), "message": e.message}
                                                    for e in errors[:20]]})


def canonical_sha256(obj) -> str:
    """SHA-256 of the canonical JSON (sorted keys, no whitespace, UTF-8) - the contract's digest rule."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
