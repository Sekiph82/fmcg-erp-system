# Flow DSL design ported from AI Native Call Center (Apache-2.0, Copyright 2026 Rason Yang): docs/flow-authoring.md,
# internal/flow/spec.go, load.go, predicate.go (ai-native-callcenter-main.zip). Re-expressed in Python, no code copied verbatim.
"""Voice flows (M56.S06.T002): a strict JSON flow file the voice agent follows on campaign calls.

"Thick tools, thin flow": the flow owns the phase (what is said verbatim, which tools may run, where a tool result leads), the ERP
tools own facts and rules (bill amounts from dunning, promises to pay, callbacks). No model is involved: the caller's words are
matched to a closed set of intents (yes / no / not_owner / dispute / human / bye / date / day / any) in EN, SW and TR, and each
node maps intents to its allowed tools. Unknown fields, unknown tools, unknown intents, unknown operators or dangling targets are
load errors, as in `flow.Load`: a typo is caught when the flow is saved, not on a customer's call.

Each node: announce (verbatim, {slots.<tool>.<field>} placeholders from tool results only), on (intent -> tool, with an optional
argument taken from the words), tools (allowed here), transitions (tool result + condition -> next node, by priority),
terminal (the call ends there; "end": "transfer" hands it to a person by callback, campaign calls never live-transfer).
Global: alwaysAllowedTools (a person and hang-up are always reachable), global on/transitions, maxTurns, closingTarget,
fallbackTarget (after `maxMisses` unmatched turns), maxDurationSec.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

LANGS = ("en", "sw", "tr")
OPS = ("EQ", "NE", "GT", "LT", "GE", "LE", "IS_NULL", "IS_NOT_NULL", "IN", "NOT_IN", "CONTAINS")
TOOLS = ("bill_lookup", "promise_record", "dispute_record", "lead_record", "visit_book", "transfer_to_agent", "hangup")
FLOW_DIR = Path(__file__).resolve().parent.parent / "voice_flows"

INTENTS: dict[str, re.Pattern] = {
    "not_owner": re.compile(r"\b(not (me|him|her|the owner)|wrong (number|person)|he is not|she is not|si mimi|siye|sio yeye|"
                            r"ben değilim|o değil|yanlış numara)\b", re.I),
    "human": re.compile(r"\b(human|person|agent|someone|representative|mtu|wakala|temsilci|insan|yetkili)\b", re.I),
    "dispute": re.compile(r"\b(already paid|wrong amount|not correct|dispute|i paid|nimeshalipa|si sahihi|nimelipa|ödedim|"
                          r"yanlış tutar|itiraz|hatalı)\b", re.I),
    "bye": re.compile(r"\b(bye|goodbye|stop calling|not interested|don'?t call|kwaheri|sitaki|acha|hoşça kal|istemiyorum|aramayın)\b", re.I),
    "no": re.compile(r"^\W*(no|nope|hapana|hayır|hayir)\b", re.I),
    "yes": re.compile(r"^\W*(yes|yeah|yep|correct|speaking|that'?s me|ndiyo|ndio|ni mimi|evet|benim|doğru)\b", re.I),
    "date": re.compile(r"\b(today|tomorrow|next week|monday|tuesday|wednesday|thursday|friday|saturday|\d{1,2}(st|nd|rd|th)?|"
                       r"leo|kesho|wiki ijayo|bugün|yarın|haftaya)\b", re.I),
    "day": re.compile(r"\b(today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|leo|kesho|bugün|yarın|"
                      r"pazartesi|salı|çarşamba|perşembe|cuma|cumartesi|jumatatu|jumanne|jumatano|alhamisi|ijumaa|jumamosi)\b", re.I),
    "any": re.compile(r"\S"),
}
INTENT_ORDER = ("not_owner", "human", "dispute", "bye", "date", "day", "no", "yes", "any")   # a day before "no": "no problem, Friday"
WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "jumatatu": 0, "jumanne": 1,
            "jumatano": 2, "alhamisi": 3, "ijumaa": 4, "jumamosi": 5, "pazartesi": 0, "salı": 1, "çarşamba": 2, "perşembe": 3,
            "cuma": 4, "cumartesi": 5}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Text(_Strict):
    en: str
    sw: str
    tr: str


class Condition(_Strict):
    slot: str
    op: Literal[OPS]  # type: ignore[valid-type]
    value: Any = None


class Transition(_Strict):
    tool: Literal[TOOLS]  # type: ignore[valid-type]
    condition: Optional[Condition] = None
    target: str
    priority: int = 0


class OnIntent(_Strict):
    intent: Literal[INTENT_ORDER]  # type: ignore[valid-type]
    tool: Literal[TOOLS]  # type: ignore[valid-type]
    arg: Optional[Literal["date", "day", "text"]] = None


class Node(_Strict):
    announce: Optional[Text] = None
    reprompt: Optional[Text] = None
    tools: list[Literal[TOOLS]] = Field(default_factory=list)  # type: ignore[valid-type]
    on: list[OnIntent] = Field(default_factory=list)
    transitions: list[Transition] = Field(default_factory=list)
    terminal: bool = False
    end: Optional[Literal["hangup", "transfer"]] = None


class Global(_Strict):
    rules: Text
    alwaysAllowedTools: list[Literal[TOOLS]]  # type: ignore[valid-type]
    on: list[OnIntent] = Field(default_factory=list)
    transitions: list[Transition] = Field(default_factory=list)
    maxTurns: int = Field(20, ge=1, le=60)
    maxMisses: int = Field(2, ge=1, le=5)
    maxDurationSec: int = Field(300, ge=30, le=1800)
    closingTarget: str
    fallbackTarget: str


class Flow(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{2,60}$")
    specVersion: Literal["povu-v1"]
    purpose: Literal["collections", "lead_qualification", "field_visit"]
    initialNode: str
    global_: Global = Field(alias="global")
    nodes: dict[str, Node]

    @model_validator(mode="after")
    def _references(self):
        names = set(self.nodes)
        g = self.global_
        for label, target in (("initialNode", self.initialNode), ("global.closingTarget", g.closingTarget),
                              ("global.fallbackTarget", g.fallbackTarget)):
            if target not in names:
                raise ValueError(f"{label} names an unknown node {target!r}")
        if not {"transfer_to_agent", "hangup"} <= set(g.alwaysAllowedTools):
            raise ValueError("global.alwaysAllowedTools must include transfer_to_agent and hangup (a person is always reachable)")
        for nname, n in [("global", g), *self.nodes.items()]:
            for t in n.transitions:
                if t.target not in names:
                    raise ValueError(f"{nname}: transition on {t.tool} names an unknown node {t.target!r}")
            allowed = set(g.alwaysAllowedTools) | set(getattr(n, "tools", []))
            for o in n.on:
                if nname != "global" and o.tool not in allowed:
                    raise ValueError(f"{nname}: intent {o.intent} uses tool {o.tool} that is not allowed in this node")
        for nname, n in self.nodes.items():
            if n.terminal and n.announce is None:
                raise ValueError(f"{nname}: a terminal node must announce its closing line")
            if not n.terminal and not n.on:
                raise ValueError(f"{nname}: a non-terminal node needs at least one intent")
        return self


class FlowError(ValueError):
    pass


def load(doc: dict | str) -> Flow:
    """Validate a flow document; unknown fields and dangling references are errors with the path that is wrong."""
    try:
        return Flow.model_validate(json.loads(doc) if isinstance(doc, str) else doc)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "flow"
        raise FlowError(f"{where}: {first['msg']}") from None


def seed(name: str) -> dict:
    return json.loads((FLOW_DIR / f"{name}.json").read_text(encoding="utf-8"))


# ── runtime ──────────────────────────────────────────────────────────────────

Tool = Callable[[str, dict], Awaitable[dict]]      # (tool name, args) -> result dict


def _slot(slots: dict, path: str):
    cur: Any = slots
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def holds(c: Optional[Condition], slots: dict) -> bool:
    if c is None:
        return True
    a, v = _slot(slots, c.slot), c.value
    if c.op == "IS_NULL":
        return a is None
    if c.op == "IS_NOT_NULL":
        return a is not None
    if c.op in ("EQ", "NE"):
        same = (_num(a) == _num(v)) if _num(a) is not None and _num(v) is not None else str(a) == str(v)
        return same if c.op == "EQ" else not same
    if c.op in ("IN", "NOT_IN"):
        inside = str(a) in [str(x) for x in (v or [])]
        return inside if c.op == "IN" else not inside
    if c.op == "CONTAINS":
        return a is not None and str(v) in str(a)
    x, y = _num(a), _num(v)
    if x is None or y is None:
        return False
    return {"GT": x > y, "LT": x < y, "GE": x >= y, "LE": x <= y}[c.op]


def intent_of(text: str) -> list[str]:
    return [k for k in INTENT_ORDER if INTENTS[k].search(text or "")]


def parse_day(text: str, today: date) -> Optional[str]:
    t = (text or "").lower()
    if re.search(r"\b(today|leo|bugün)\b", t):
        return today.isoformat()
    if re.search(r"\b(tomorrow|kesho|yarın)\b", t):
        return (today + timedelta(days=1)).isoformat()
    if re.search(r"\b(next week|wiki ijayo|haftaya)\b", t):
        return (today + timedelta(days=7)).isoformat()
    for word, wd in WEEKDAYS.items():
        if re.search(rf"\b{word}\b", t):
            return (today + timedelta(days=(wd - today.weekday()) % 7 or 7)).isoformat()
    m = re.search(r"\b(\d{1,2})(st|nd|rd|th)?\b", t)
    if m and 1 <= int(m.group(1)) <= 31:
        d = int(m.group(1))
        y, mo = (today.year, today.month) if d >= today.day else ((today.year + (today.month == 12)), today.month % 12 + 1)
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return None
    return None


def render(t: Optional[Text], lang: str, slots: dict) -> Optional[str]:
    if t is None:
        return None
    return re.sub(r"\{slots\.([a-z_]+(?:\.[a-z_]+)*)\}", lambda m: str(_slot(slots, m.group(1)) or ""), getattr(t, lang))


class Run:
    """One call through a flow. state is JSON (kept on the voice session): node, turns, misses, slots, done, end."""

    def __init__(self, flow: Flow, lang: str, state: Optional[dict] = None, today: Optional[date] = None):
        self.flow, self.lang = flow, lang if lang in LANGS else "en"
        self.state = state or {"node": flow.initialNode, "turns": 0, "misses": 0, "slots": {}, "done": False, "end": None}
        self.today = today or date.today()

    @property
    def node(self) -> Node:
        return self.flow.nodes[self.state["node"]]

    def opening(self) -> str:
        return render(self.node.announce, self.lang, self.state["slots"]) or ""

    async def _enter(self, name: str, said: list[str]) -> None:
        self.state["node"], self.state["misses"] = name, 0
        line = render(self.node.announce, self.lang, self.state["slots"])
        if line:
            said.append(line)
        if self.node.terminal:
            self.state["done"], self.state["end"] = True, self.node.end or "hangup"

    async def step(self, text: str, tools: Tool) -> dict:
        """Caller said `text`. Returns {"say": [...], "done": bool, "end": "hangup"|"transfer"|None, "tool": name|None}."""
        said: list[str] = []
        if self.state["done"]:
            return {"say": said, "done": True, "end": self.state["end"], "tool": None}
        g, n = self.flow.global_, self.node
        self.state["turns"] += 1
        if self.state["turns"] > g.maxTurns:
            await self._enter(g.closingTarget, said)
            return {"say": said, "done": self.state["done"], "end": self.state["end"], "tool": None}
        found = intent_of(text)
        rule = next((o for k in found for o in [*n.on, *g.on] if o.intent == k), None)
        if rule is None or rule.tool not in set(n.tools) | set(g.alwaysAllowedTools):
            self.state["misses"] += 1
            if self.state["misses"] > g.maxMisses:
                await self._enter(g.fallbackTarget, said)
            else:
                said.append(render(n.reprompt, self.lang, self.state["slots"]) or self.opening())
            return {"say": said, "done": self.state["done"], "end": self.state["end"], "tool": None}
        args: dict = {}
        if rule.arg in ("date", "day"):
            args["date"] = parse_day(text, self.today)
        elif rule.arg == "text":
            args["text"] = text[:500]
        result = await tools(rule.tool, args)
        self.state["slots"][rule.tool] = {**{k: v for k, v in result.items()}, "args": args}
        slots = {**self.state["slots"], "result": result}
        nxt = sorted((t for t in [*n.transitions, *g.transitions] if t.tool == rule.tool and holds(t.condition, slots)),
                     key=lambda t: -t.priority)
        if nxt:
            await self._enter(nxt[0].target, said)
        elif rule.tool == "hangup":
            await self._enter(g.closingTarget, said)
        else:
            said.append(render(n.reprompt, self.lang, self.state["slots"]) or self.opening())
        return {"say": said, "done": self.state["done"], "end": self.state["end"], "tool": rule.tool}
