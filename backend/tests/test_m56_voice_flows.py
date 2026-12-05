"""M56.S06.T002 voice flows without a database: the strict loader and a scenario simulator (in the style of AI Native Call
Center's internal/flowsim) that walks each POVU seed flow with scripted caller lines and scripted tool results.
Synthetic POVU data only."""
import asyncio
import copy
from datetime import date

import pytest

from app.services import voice_flow as vf

TODAY = date(2026, 12, 7)          # a Monday
BILL = {"found": 1, "amount": "48,500.00", "due_date": "2026-11-20", "days_overdue": 17}


def run(name, lines, lang="en", tools=None, slots=None):
    flow = vf.load(vf.seed(name))
    r = vf.Run(flow, lang, today=TODAY)
    r.state["slots"]["contact"] = slots or {"last4": "5115"}
    calls = []

    async def tool(n, args):
        calls.append((n, args))
        res = (tools or {}).get(n)
        return res(args) if callable(res) else (res or {"ok": 1, "recorded": 1, "booked": 1})
    said = [r.opening()]
    out = None
    for line in lines:
        out = asyncio.run(r.step(line, tool))
        said += out["say"]
        if out["done"]:
            break
    return said, calls, out, r


def test_seed_flows_load_in_three_languages():
    for name in ("early_collections", "lead_qualification", "field_service_appointment"):
        f = vf.load(vf.seed(name))
        for n in f.nodes.values():
            for t in (n.announce, n.reprompt):
                if t:
                    assert t.en and t.sw and t.tr


@pytest.mark.parametrize("mutate,msg", [
    (lambda d: d.update(surprise=1), "surprise"),
    (lambda d: d["nodes"]["greet"].update(annouce={"en": "x", "sw": "x", "tr": "x"}), "annouce"),
    (lambda d: d["nodes"]["greet"]["on"].append({"intent": "maybe", "tool": "hangup"}), "intent"),
    (lambda d: d["nodes"]["greet"]["transitions"][0].update(target="nowhere"), "nowhere"),
    (lambda d: d["nodes"]["greet"]["transitions"][0]["condition"].update(op="LIKE"), "op"),
    (lambda d: d["global"].update(alwaysAllowedTools=["hangup"]), "person is always reachable"),
    (lambda d: d["nodes"]["greet"]["on"].append({"intent": "date", "tool": "promise_record"}), "not allowed in this node"),
    (lambda d: d["nodes"]["greet"].update(tools=["bill_lookup", "send_money"]), "tools"),
])
def test_loader_rejects_unknown_or_dangling(mutate, msg):
    d = copy.deepcopy(vf.seed("early_collections"))
    mutate(d)
    with pytest.raises(vf.FlowError, match=msg):
        vf.load(d)


def test_collections_non_owner_hears_no_bill_details_and_call_ends_politely():
    for line in ("No, he is not here", "Wrong number", "hapana, si mimi", "hayır, ben değilim"):
        said, calls, out, _ = run("early_collections", [line], tools={"bill_lookup": BILL})
        text = " ".join(said)
        assert "48,500" not in text and "KES" not in text and "overdue" not in text.lower()
        assert ("bill_lookup", {}) not in calls and out["done"] and out["end"] == "hangup"
        assert said[-1] in {vf.render(vf.load(vf.seed("early_collections")).nodes["finish"].announce, l, {}) for l in vf.LANGS}


def test_collections_owner_promise_records_a_date():
    said, calls, out, r = run("early_collections", ["Yes, speaking", "I can pay on Friday"], tools={"bill_lookup": BILL})
    assert "KES 48,500.00" in said[1] and "17 days" in said[1]
    assert calls[-1] == ("promise_record", {"date": "2026-12-11"}) and out["end"] == "hangup" and "2026-12-11" in said[-1]
    assert not any(w in " ".join(said).lower() for w in ("police", "court", "legal action", "blacklist"))   # no threats


def test_collections_dispute_goes_to_a_person_without_arguing():
    said, calls, out, _ = run("early_collections", ["ndiyo", "nimeshalipa tayari"], lang="sw", tools={"bill_lookup": BILL})
    assert calls[-1][0] == "dispute_record" and calls[-1][1]["text"] == "nimeshalipa tayari"
    assert out["end"] == "transfer" and "atakupigia" in said[-1]


def test_collections_no_bill_and_fallback_and_turn_limit():
    said, _, out, _ = run("early_collections", ["yes"], tools={"bill_lookup": {"found": 0}})
    assert "nothing overdue" in said[-1] and out["end"] == "hangup"
    said, calls, out, _ = run("early_collections", ["mmm", "eh", "what"])          # three unmatched turns -> a person calls back
    assert out["end"] == "transfer" and not calls
    said, _, out, _ = run("early_collections", ["yes", "eh"] + ["hmm"] * 20, tools={"bill_lookup": BILL})
    assert out["done"]


def test_lead_and_field_visit_flows():
    said, calls, out, _ = run("lead_qualification", ["yes", "about 40 cartons", "Tuesday"])
    assert [c[0] for c in calls] == ["lead_record", "lead_record", "visit_book"] and calls[-1][1] == {"date": "2026-12-08"}
    assert out["end"] == "hangup" and "2026-12-08" in said[-1]
    said, calls, out, _ = run("field_service_appointment", ["Jumamosi"], lang="sw")
    assert calls == [("visit_book", {"date": "2026-12-12"})] and "atakutembelea 2026-12-12" in said[-1]
    said, calls, out, _ = run("field_service_appointment", ["kesho", "Thursday"], tools={"visit_book": lambda a: {"booked": 0}})
    assert not out or not out["done"]                                   # a refused day keeps asking
    said, calls, out, _ = run("field_service_appointment", ["I want to talk to a person"])
    assert calls == [("transfer_to_agent", {})] and out["end"] == "transfer"


def test_parse_day():
    assert vf.parse_day("tomorrow", TODAY) == "2026-12-08" and vf.parse_day("next week", TODAY) == "2026-12-14"
    assert vf.parse_day("on the 3rd", TODAY) == "2027-01-03" and vf.parse_day("cuma", TODAY) == "2026-12-11"
    assert vf.parse_day("whenever", TODAY) is None
