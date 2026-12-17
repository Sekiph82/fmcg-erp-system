"""M60 INT-R029 gate warning (FastAPI "Duplicate Operation ID"): one function bound to several HTTP methods gave every method the
same OpenAPI operationId, which breaks generated API clients. No database needed."""
import collections
import warnings


def test_every_openapi_operation_id_is_unique():
    from app.main import app
    app.openapi_schema = None                                  # build it again here, so its warnings are seen
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        spec = app.openapi()
    ids = collections.Counter(op["operationId"] for item in spec["paths"].values() for op in item.values()
                              if isinstance(op, dict) and "operationId" in op)
    assert not [i for i, n in ids.items() if n > 1]
    assert not [str(w.message) for w in seen if "Duplicate Operation ID" in str(w.message)]
