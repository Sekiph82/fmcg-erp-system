"""M52 remediation: a path-parameter route registered before a more specific sibling must not swallow it
(e.g. GET /api/v1/bom/{bom_id} answering /api/v1/bom/substitute-groups with 422)."""
import re

from fastapi.routing import iter_route_contexts
from starlette.routing import compile_path

from app.main import app

_SAMPLE = {"uuid": "00000000-0000-4000-8000-000000000000", "int": "1", "float": "1.0", "path": "probe"}


def _probe(path: str) -> str:
    return re.sub(r"\{\w+(?::(\w+))?\}", lambda m: _SAMPLE.get(m.group(1) or "", "probe"), path)


def _literal_segments(path: str) -> int:
    return sum(1 for s in path.split("/") if s and "{" not in s)


def test_no_route_is_shadowed_by_an_earlier_less_specific_param_route():
    routes = [(c.path, c.methods or set()) for c in iter_route_contexts(app.routes)]
    assert len(routes) > 1000   # included routers are flattened, not just the top-level ones
    shadowed = []
    for i, (path, methods) in enumerate(routes):
        probe = _probe(path)
        for earlier, emethods in routes[:i]:
            if ("{" in earlier and emethods & methods and earlier != path
                    and _literal_segments(earlier) < _literal_segments(path)
                    and compile_path(earlier)[0].match(probe)):
                shadowed.append(f"{sorted(methods & emethods)} {path} <- {earlier}")
                break
    assert not shadowed, "\n".join(shadowed)
