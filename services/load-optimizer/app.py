"""M57.S03.T008 shared load optimizer (pallet / container / vehicle), beside the ERP. A stateless JSON service around PackingSolver
(MIT, built without CLP, HiGHS as LP solver; licence review: coordination/milestones/M57/evidence/S03_T008_licence_review.md).

It only PROPOSES a load plan; the ERP keeps WMS, picking, dispatch and the load decision (a person accepts a plan in the ERP).
Callers: the ERP proxy POST /api/v1/logistics/load-plans/solve (staff and service accounts with scope load_plan.solve) - PackLab
calls the ERP, never this service directly, so access control and audit stay in one place.

POST /v1/solve  {"objective": "bin_packing" | "knapsack", "time_limit_s": 1..60,
                 "bins":  [{"id": "PAL-EUR", "length_mm": 1200, "width_mm": 800, "height_mm": 1500, "max_weight_kg": 1000,
                            "copies": 10}],
                 "items": [{"id": "CTN-POVU-ALC-1Lx12", "length_mm": 400, "width_mm": 300, "height_mm": 250,
                            "weight_kg": 13.2, "copies": 40, "rotate": "upright" | "none" | "any",
                            "max_weight_above_kg": 120}]}
-> {"solver": "packingsolver", "feasible": bool, "optimal": bool, "bins_used": n, "unplaced": {"item id": count},
    "bins": [{"bin_id", "copies", "weight_kg", "volume_load", "items": [{"item_id", "x_mm", "y_mm", "z_mm", "rotation"}]}]}
GET /health -> {"status": "ok", "solver": "packingsolver", "version": ...}
Dimensions are whole millimetres, weights kilograms (grams inside, integers); no network access, no state, no secrets.
"""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BODY = 1_000_000
MAX_ITEMS, MAX_COPIES, MAX_BINS = 200, 5000, 50
ROTATIONS = {"none": ["XYZ"], "upright": ["XYZ", "YXZ"], "any": ["XYZ", "YXZ", "ZYX", "YZX", "XZY", "ZXY"]}


class Invalid(ValueError):
    pass


def _num(v, name, lo, hi) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not lo <= v <= hi:
        raise Invalid(f"{name} must be a number between {lo} and {hi}")
    return float(v)


def _int(v, name, lo, hi) -> int:
    return int(round(_num(v, name, lo, hi)))


def validate(doc: dict) -> dict:
    if not isinstance(doc, dict):
        raise Invalid("body must be a JSON object")
    objective = doc.get("objective", "bin_packing")
    if objective not in ("bin_packing", "knapsack"):
        raise Invalid("objective must be bin_packing or knapsack")
    bins, items = doc.get("bins"), doc.get("items")
    if not isinstance(bins, list) or not 1 <= len(bins) <= MAX_BINS:
        raise Invalid(f"bins: 1..{MAX_BINS} bin types")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise Invalid(f"items: 1..{MAX_ITEMS} item types")
    out = {"objective": objective, "time_limit_s": _int(doc.get("time_limit_s", 5), "time_limit_s", 1, 60), "bins": [], "items": []}
    for i, b in enumerate(bins):
        if not isinstance(b, dict) or not isinstance(b.get("id"), str) or not b["id"]:
            raise Invalid(f"bins[{i}].id is required")
        out["bins"].append({"id": b["id"][:80], "x": _int(b.get("length_mm"), f"bins[{i}].length_mm", 1, 20000),
                            "y": _int(b.get("width_mm"), f"bins[{i}].width_mm", 1, 5000),
                            "z": _int(b.get("height_mm"), f"bins[{i}].height_mm", 1, 5000),
                            "max_weight_g": round(_num(b.get("max_weight_kg", 40000), f"bins[{i}].max_weight_kg", 0.001, 60000) * 1000),
                            "copies": _int(b.get("copies", 1), f"bins[{i}].copies", 1, 500)})
    total = 0
    for i, it in enumerate(items):
        if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not it["id"]:
            raise Invalid(f"items[{i}].id is required")
        rot = it.get("rotate", "upright")
        if rot not in ROTATIONS:
            raise Invalid(f"items[{i}].rotate must be none, upright or any")
        copies = _int(it.get("copies", 1), f"items[{i}].copies", 1, MAX_COPIES)
        total += copies
        mwa = it.get("max_weight_above_kg")
        out["items"].append({"id": it["id"][:80], "x": _int(it.get("length_mm"), f"items[{i}].length_mm", 1, 20000),
                             "y": _int(it.get("width_mm"), f"items[{i}].width_mm", 1, 5000),
                             "z": _int(it.get("height_mm"), f"items[{i}].height_mm", 1, 5000),
                             "weight_g": max(1, round(_num(it.get("weight_kg"), f"items[{i}].weight_kg", 0.001, 60000) * 1000)),
                             "max_weight_above_g": None if mwa is None else round(_num(mwa, f"items[{i}].max_weight_above_kg", 0, 60000) * 1000),
                             "copies": copies, "rotations": ROTATIONS[rot]})
    if total > MAX_COPIES:
        raise Invalid(f"at most {MAX_COPIES} item copies per request")
    return out


def solve(req: dict) -> dict:
    import packingsolver.box as psb
    b = psb.InstanceBuilder()
    b.set_objective(psb.Objective.BinPacking if req["objective"] == "bin_packing" else psb.Objective.Knapsack)
    for bin_ in req["bins"]:
        b.add_bin_type(bin_["x"], bin_["y"], bin_["z"], maximum_weight=bin_["max_weight_g"], copies=bin_["copies"])
    for it in req["items"]:
        kw = {"rotations": [getattr(psb.Rotation, r) for r in it["rotations"]], "weight": it["weight_g"], "copies": it["copies"]}
        if it["max_weight_above_g"] is not None:
            kw["maximum_weight_above"] = it["max_weight_above_g"]
        b.add_item_type(it["x"], it["y"], it["z"], **kw)
    instance = b.build()
    params = psb.OptimizeParameters()
    params.time_limit = req["time_limit_s"]
    params.verbosity_level = 0
    output = psb.optimize(instance, params)
    sol = output.solution
    placed = {i: 0 for i in range(len(req["items"]))}
    bins = []
    for pos in range(sol.number_of_different_bins()):
        sb = sol.bin(pos)
        rows = []
        for item in sb.items:
            placed[item.item_type_id] += sb.copies
            rows.append({"item_id": req["items"][item.item_type_id]["id"], "x_mm": item.x, "y_mm": item.y, "z_mm": item.z,
                         "rotation": str(item.rotation).rsplit(".", 1)[-1]})
        bins.append({"bin_id": req["bins"][sb.bin_type_id]["id"], "copies": sb.copies, "weight_kg": round(sb.weight / 1000, 3),
                     "items": rows})
    unplaced = {req["items"][i]["id"]: req["items"][i]["copies"] - n for i, n in placed.items() if req["items"][i]["copies"] > n}
    return {"solver": "packingsolver", "feasible": bool(sol.feasible()), "optimal": bool(output.is_proven_optimal()),
            "bins_used": sol.number_of_bins(), "unplaced": unplaced, "bins": bins}


class Handler(BaseHTTPRequestHandler):
    server_version = "povu-load-optimizer"

    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        if self.path != "/health":
            return self._send(404, {"error": "not_found"})
        from importlib.metadata import version
        return self._send(200, {"status": "ok", "solver": "packingsolver", "version": version("packingsolver")})

    def do_POST(self):  # noqa: N802
        if self.path != "/v1/solve":
            return self._send(404, {"error": "not_found"})
        token = os.environ.get("LOAD_OPTIMIZER_TOKEN", "")
        if token and self.headers.get("Authorization", "") != f"Bearer {token}":
            return self._send(401, {"error": "unauthorized"})
        size = int(self.headers.get("Content-Length") or 0)
        if size <= 0 or size > MAX_BODY:
            return self._send(413 if size > MAX_BODY else 400, {"error": "body_size"})
        try:
            req = validate(json.loads(self.rfile.read(size)))
        except (Invalid, ValueError, TypeError) as exc:
            return self._send(422, {"error": "validation_failed", "message": str(exc)})
        return self._send(200, solve(req))

    def log_message(self, fmt, *args):   # one line per request, no bodies
        print(f"{self.address_string()} {fmt % args}", flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8090"))), Handler).serve_forever()
