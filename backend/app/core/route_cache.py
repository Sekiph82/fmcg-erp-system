"""M52.S01.T001 route-match memo for FastAPI's included routers.

FastAPI >= 0.13x resolves a request by walking every included APIRoute linearly (about 3,200 routes here, twice per request, also for /health):
measured 70-90% of the cost of a trivial request. `_IncludedRouter._match` is a pure function of (method, root_path, path), so a full match can be
remembered. Results (full, wrong-method and no match) are kept in a bounded LRU (paths that embed ids churn it and take the normal linear walk); the child scope is
copied on every hit so request handling can never mutate the cached one. Falls back to the stock behaviour if FastAPI's internals differ
(different version) or ROUTE_MATCH_CACHE=0. Routes are static after startup; call `clear()` if code ever adds routes later.
"""
from __future__ import annotations

import os
from collections import OrderedDict

_cache: "OrderedDict[tuple, tuple]" = OrderedDict()
MAXSIZE = int(os.environ.get("ROUTE_MATCH_CACHE_SIZE", "8192"))
installed = False


def clear() -> None:
    _cache.clear()


def install() -> bool:
    global installed
    if installed or os.environ.get("ROUTE_MATCH_CACHE", "1") == "0":
        return installed
    try:
        from fastapi import routing as fr
        cls = fr._IncludedRouter
        orig = cls._match
    except Exception:
        return False

    def _match(self, scope):
        key = (id(self), scope.get("method"), scope.get("root_path", ""), scope.get("path"))
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            match, child, route, ctx = hit
            return match, {k: (dict(v) if isinstance(v, dict) else v) for k, v in child.items()}, route, ctx
        res = orig(self, scope)
        _cache[key] = res          # FULL, PARTIAL (wrong method) and NONE are all deterministic for a static route table
        if len(_cache) > MAXSIZE:
            _cache.popitem(last=False)
        match, child, route, ctx = res
        return match, {k: (dict(v) if isinstance(v, dict) else v) for k, v in child.items()}, route, ctx

    cls._match = _match
    installed = True
    return True
