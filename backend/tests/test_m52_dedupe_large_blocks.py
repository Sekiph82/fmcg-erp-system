"""M52 G15: duplicate search in a large name block. A block of more than 200 records with the same name prefix used to be cut at
the first 200, so duplicates among later records were never suggested. Now every record is compared with its sorted neighbours.
No database: block_pairs is pure."""
from app.services import dedupe_service as dd


def _rec(i, name):
    return {"id": f"id-{i:04d}", "label": name, "n": dd.norm_name(name)}


def test_small_block_compares_every_pair():
    group = [_rec(i, f"POVU shop {i}") for i in range(30)]
    assert sum(1 for _ in dd.block_pairs(group)) == 30 * 29 // 2


def test_duplicates_past_the_first_200_records_of_a_large_block_are_found():
    group = [_rec(i, f"POVU duka {i:04d} Nakuru") for i in range(600)]
    group.insert(350, _rec(9001, "POVU Mama Njeri Supermarket Kisumu"))
    group.append(_rec(9002, "POVU Mama Njeri Supermarkt Kisumu"))            # a typo twin, far apart in the input order
    pairs = {tuple(sorted((a["id"], b["id"]))) for a, b in dd.block_pairs(group)}
    assert ("id-9001", "id-9002") in pairs
    a, b = next(r for r in group if r["id"] == "id-9001"), next(r for r in group if r["id"] == "id-9002")
    assert dd.pair_score(a, b)[0] >= 0.7                                      # and it scores as a duplicate candidate
    assert len(pairs) <= len(group) * dd.WINDOW                               # bounded: not all 180,000 pairs


def test_every_record_of_a_large_block_takes_part():
    group = [_rec(i, f"POVU duka {i:04d}") for i in range(450)]
    touched = {r["id"] for pair in dd.block_pairs(group) for r in pair}
    assert touched == {r["id"] for r in group}
