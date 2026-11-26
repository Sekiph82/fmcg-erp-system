"""M52: the single-pass JSON fast path must produce exactly the bytes of the original jsonable_encoder + NaN->null path."""
import datetime, enum, json, uuid
from decimal import Decimal
from typing import Any, Optional

from pydantic import BaseModel
from fastapi._compat import ModelField

import app.core.json_numbers as jn


class Color(str, enum.Enum):
    RED = "red"


class Row(BaseModel):
    id: uuid.UUID
    d: Decimal
    d_int: Decimal
    f: float
    when: datetime.datetime
    day: datetime.date
    c: Color
    tags: list[str]
    nested: dict[str, Any]
    opt: Optional[Decimal] = None


def _field(tp):
    from fastapi.utils import create_model_field
    return create_model_field(name="r", type_=tp, mode="serialization")



def test_fast_path_matches_original_bytes():
    jn.install()
    f = _field(list[Row])
    rows = [Row(id=uuid.uuid4(), d=Decimal("1250.5000"), d_int=Decimal("1E+3"), f=1.5, when=datetime.datetime(2026, 11, 27, 1, 2, 3, tzinfo=datetime.timezone.utc),
                day=datetime.date(2026, 11, 27), c=Color.RED, tags=["dish liquid", "café"], nested={"a": [Decimal("0.10"), None, {"b": uuid.UUID(int=5)}]})]
    fast = f.serialize_json(rows)
    # reference: original semantics computed with the saved original serializer
    from pydantic import TypeAdapter
    ref = json.dumps(jn._finite(jn.jsonable_encoder(TypeAdapter(list[Row]).dump_python(rows))), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    assert fast == ref


def test_nan_becomes_null_and_non_str_keys_fall_back():
    jn.install()
    f = _field(dict[str, Any])
    assert f.serialize_json({"x": float("nan"), "y": Decimal("2.50")}) == b'{"x":null,"y":2.5}'
    g = _field(dict[Any, Any])
    out = json.loads(g.serialize_json({uuid.UUID(int=1): Decimal("3")}))
    assert out == {str(uuid.UUID(int=1)): 3}
