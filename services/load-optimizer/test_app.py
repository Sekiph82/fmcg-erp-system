"""M57.S03.T008 load optimizer self-test (run inside the image: python -m pytest /app/test_app.py, or python /app/test_app.py).
Synthetic POVU cartons on a EUR pallet and in a small truck; checks the plan is physically valid (inside the bin, no overlap,
weight limit, upright rotations only) and that input limits are enforced."""
import itertools

import app

PALLET = {"id": "PAL-EUR-1500", "length_mm": 1200, "width_mm": 800, "height_mm": 1500, "max_weight_kg": 1000, "copies": 5}
CARTON = {"id": "CTN-POVU-ALC-1Lx12", "length_mm": 400, "width_mm": 300, "height_mm": 250, "weight_kg": 13.2, "copies": 60,
          "rotate": "upright"}
DIMS = {"XYZ": (0, 1, 2), "YXZ": (1, 0, 2), "ZYX": (2, 1, 0), "YZX": (1, 2, 0), "XZY": (0, 2, 1), "ZXY": (2, 0, 1)}


def _check(req_doc, res):
    req = app.validate(req_doc)
    items = {i["id"]: i for i in req["items"]}
    bins = {b["id"]: b for b in req["bins"]}
    for b in res["bins"]:
        box = bins[b["bin_id"]]
        boxes = []
        for p in b["items"]:
            it = items[p["item_id"]]
            assert p["rotation"] in it["rotations"], p
            size = [(it["x"], it["y"], it["z"])[k] for k in DIMS[p["rotation"]]]
            lo = (p["x_mm"], p["y_mm"], p["z_mm"])
            hi = tuple(lo[k] + size[k] for k in range(3))
            assert all(lo[k] >= 0 and hi[k] <= (box["x"], box["y"], box["z"])[k] for k in range(3)), (p, box)
            boxes.append((lo, hi))
        for (a0, a1), (b0, b1) in itertools.combinations(boxes, 2):
            assert any(a1[k] <= b0[k] or b1[k] <= a0[k] for k in range(3)), "overlap"
        assert b["weight_kg"] <= box["max_weight_g"] / 1000 + 1e-6


def test_pallet_plan_is_valid_and_complete():
    doc = {"objective": "bin_packing", "time_limit_s": 5, "bins": [PALLET], "items": [CARTON]}
    res = app.solve(app.validate(doc))
    assert res["feasible"] and not res["unplaced"], res
    assert sum(len(b["items"]) * b["copies"] for b in res["bins"]) == 60
    assert res["bins_used"] == 2      # 1200x800 / 400x300 = 8 per layer, 1500 / 250 = 6 layers: 48 per pallet < 60
    _check(doc, res)


def test_weight_limit_splits_the_load():
    heavy = {**CARTON, "id": "CTN-POVU-JC5Lx4", "weight_kg": 21.0, "copies": 60}
    doc = {"objective": "bin_packing", "time_limit_s": 5, "bins": [{**PALLET, "max_weight_kg": 600}], "items": [heavy]}
    res = app.solve(app.validate(doc))
    assert res["feasible"] and not res["unplaced"]
    assert res["bins_used"] >= 3          # 60 x 21 kg = 1260 kg, 600 kg per pallet
    _check(doc, res)


def test_input_limits():
    for bad in ({}, {"bins": [], "items": [CARTON]}, {"bins": [PALLET], "items": [{**CARTON, "length_mm": -1}]},
                {"bins": [PALLET], "items": [{**CARTON, "rotate": "sideways"}]},
                {"bins": [PALLET], "items": [{**CARTON, "copies": 6000}]}):
        try:
            app.validate(bad)
        except app.Invalid:
            continue
        raise AssertionError(f"accepted {bad}")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
