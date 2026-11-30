#!/usr/bin/env python
"""M52.S02.T046 - social / advertising / audience acceptance matrix, derived from the code (not from memory).

Sources imported here: services/social_formats (networks, formats, scheduling, insights, moderation, with the exact reason for
every unavailable one), services/ads_adapters (the four ad adapters, objectives, levels, minimum budgets), services/audience_sync_adapters
(providers, operations, minimum list sizes) and the route tables of endpoints/{social,social_m49,ads,ads_lifecycle,audience_sync,
marketing_studio}.py (every operation is a route).  Run from the repo root:

    PYTHONIOENCODING=utf-8 python backend/scripts/m52_social_ads_matrix.py [--merge]

Writes coordination/milestones/M52/personas/SOCIAL_ADS_MATRIX.json and .md.  With --merge it copies the statuses recorded by
frontend/e2e/social-ads-matrix.mjs (results/social_ads/*.json) into the cells and recounts.
A cell = persona x platform x subject (format or operation) x operation x viewport x locale (desktop|mobile x en|tr|sw).
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "coordination" / "milestones" / "M52" / "personas"
sys.path.insert(0, str(ROOT / "backend"))

ENVS = ["desktop.en", "desktop.tr", "desktop.sw", "mobile.en", "mobile.tr", "mobile.sw"]   # sw added (M52 R-A4 / T047)
PERSONAS = {
    "marketer": {"login": "m52_marketing_manager", "role": "marketing_manager", "rights": "marketing.view + marketing.edit (no approve)"},
    "approver": {"login": "m52_cmo", "role": "cmo", "rights": "marketing.approve + crm.edit_all (second person)"},
    "second_editor": {"login": "m52_trade_marketing_manager", "role": "trade_marketing_manager", "rights": "marketing.edit (the second editor who approves social posts)"},
    "restricted": {"login": "m52_crm_manager", "role": "crm_manager", "rights": "marketing.view only (read-only)"},
    "admin": {"login": "m52_ads_admin", "role": "(superuser)", "rights": "superuser: ad account caps, members and LIVE activation are admin-only"},
    "finance_approver": {"login": "m52_finance_manager", "role": "finance_manager", "rights": "finance.approve (Marketing Studio budget approval)"},
}


def routes(path: str) -> list[str]:
    t = (ROOT / "backend" / "app" / "api" / "v1" / "endpoints" / path).read_text(encoding="utf-8")
    return [f"{m.group(1).upper()} {m.group(2)}" for m in re.finditer(r'@router\.(get|post|put|patch|delete)\("([^"]*)"', t)]


def build():
    from app.services import social_formats as sf
    from app.services import ads_adapters as aa
    from app.services import audience_sync_adapters as ad
    from app.services import ads_creatives as cr
    from app.services import social_flows as fl

    cells, meta = [], {"scope": {}, "personas": PERSONAS, "envs": ENVS, "routes": {}}
    meta["routes"] = {f: routes(f) for f in ("social.py", "social_m49.py", "ads.py", "ads_lifecycle.py", "audience_sync.py", "marketing_studio.py")}

    def add(domain, platform, subject, op, persona, expect, source, note="", reason=None, unsupported=False, not_built=False):
        cid = f"{domain}.{platform}.{subject}.{op}.{persona}"
        cells.append({"id": cid, "domain": domain, "platform": platform, "subject": subject, "operation": op, "persona": persona,
                      "expect": expect, "source": source, "note": note, "reason": reason, "unsupported": unsupported, "not_built": not_built,   # not_built: the platform offers it, this product does not (yet); the UI keeps it disabled
                     
                      "cells": {e: ("NOT_APPLICABLE" if expect == "NOT_APPLICABLE" else "PENDING") for e in ENVS}})

    # ------------------------------------------------------------------ organic social: network x format x lifecycle
    LIFE = [("create_draft", "marketer", "POST /posts (+ PUT /posts/{pid} to edit)"),
            ("schedule", "marketer", "scheduled_at / native schedule fields on the draft"),
            ("request_approval", "marketer", "POST /posts/{pid}/request"),
            ("approve_by_second_editor", "second_editor", "POST /posts/{pid}/approve (a second editor)"),
            ("submit", "marketer", "POST /posts/{pid}/submit (only an approved, unchanged version)"),
            ("poll_confirm", "marketer", "POST /posts/{pid}/refresh (reads the final provider state)")]
    social_nets = {}
    for n in sf.NETWORKS:
        cap = sf.capabilities(n, None)
        social_nets[n] = {"scheduling": cap.get("scheduling"), "insights": cap.get("insights"), "moderation": cap.get("moderation"), "formats": {}}
        for key, f in cap["formats"].items() if isinstance(cap["formats"], dict) else [(x["key"], x) for x in cap["formats"]]:
            social_nets[n]["formats"][key] = {"label": f["label"], "available": f["available"], "reason": f.get("reason"), "verified": f.get("verified"),
                                              "schedule": f.get("schedule"), "link": f.get("link"), "max_text": f.get("max_text"), "media": [f.get("media_min"), f.get("media_max")], "kinds": f.get("kinds")}
            if f["available"]:
                for op, who, src in LIFE:
                    add("social", n, key, op, who, "ALLOW", src, note=f.get("note") or "")
                add("social", n, key, "self_approval_refused", "marketer", "DENY", "POST /posts/{pid}/approve: 'A second editor must approve.'")
                add("social", n, key, "create_draft", "restricted", "DENY", "POST /posts needs marketing.edit (read-only user)")
            else:
                add("social", n, key, "disabled_in_ui", "marketer", "DISABLED_WITH_REASON", "GET /capabilities", reason=f.get("reason"), unsupported=True,
                    note="Option is shown disabled with the official reason; the alternative is manual export.")
        for op, who, src, expect in (("channel_add", "marketer", "POST /channels", "ALLOW"), ("failure_injection_failed", "marketer", "simulator POST /_control next_outcome/faults", "ALLOW"),
                                     ("retry_after_failure", "marketer", "POST /posts/{pid}/retry (approved posts only)", "ALLOW"),
                                     ("edit_after_approval_new_version", "marketer", "PUT /posts/{pid}: text/media change needs approval again", "ALLOW"),
                                     ("cancel", "marketer", "POST /posts/{pid}/cancel", "ALLOW"),
                                     ("double_click_submit_no_duplicate", "marketer", "claim-first publish: one provider call per post", "ALLOW"),
                                     ("never_live_badge", "marketer", "badge SIMULATED, never LIVE, in local mode", "ALLOW")):
            add("social", n, "(network)", op, who, expect, src)
        ins_ok = (cap.get("insights") or {}).get("available", None)
        if n == "tiktok":      # R-D12: private (SELF_ONLY) posts have no public post id, so no metrics read exists: blocked by design
            add("social", n, "(network)", "insights_refresh", "marketer", "DISABLED_WITH_REASON", "POST /posts/{pid}/insights/refresh (409 with the official reason)",
                reason=fl.TIKTOK_NO_METRICS, unsupported=True, note="Metrics exist only for public, moderated posts (Display API video/query); every simulated TikTok post is private.")
        else:
            add("social", n, "(network)", "insights_refresh", "marketer", "ALLOW" if ins_ok is not False else "DISABLED_WITH_REASON", "POST /posts/{pid}/insights/refresh",
                reason=None if ins_ok is not False else (cap.get("insights") or {}).get("note"), unsupported=ins_ok is False)
        if n in fl.DELETE_UNSUPPORTED:   # R-D14: delete of the live post through the network's documented call
            add("social", n, "(network)", "delete_published", "marketer", "DISABLED_WITH_REASON", "POST /posts/{pid}/delete (409 with the official reason)",
                reason=fl.DELETE_UNSUPPORTED[n], unsupported=True)
        else:
            add("social", n, "(network)", "delete_published", "marketer", "ALLOW", "POST /posts/{pid}/delete (network DELETE call, then status DELETED)")
        if n in ("x", "linkedin"):   # R-D13: publish quota (documented headers / limits) is stated in the capabilities notes
            add("social", n, "(network)", "publish_quota_stated", "marketer", "ALLOW", "GET /capabilities notes: our daily limit and the provider headers / 429 that stop posting")
        for op, v in (cap.get("moderation") or {}).items():
            avail = v["available"] if isinstance(v, dict) else v[0]
            why = v.get("reason") if isinstance(v, dict) else v[1]
            add("social", n, "(comments)", f"moderate_{op}", "marketer", "ALLOW" if avail else "DISABLED_WITH_REASON", "POST /inbox/{iid}/moderate|reply", reason=None if avail else why, unsupported=not avail)
    # TikTok specifics: never PUBLISHED before the verified final provider state; creator options + consent
    for op, src in (("creator_options_loaded", "GET /channels/{cid}/tiktok/creator-info"), ("privacy_and_consent_required", "PUT /posts/{pid}/tiktok-options (disabled until consent)"),
                    ("not_published_until_final_state", "status stays SUBMITTED/PROCESSING until the provider's PUBLISH_COMPLETE")):
        add("social", "tiktok", "(network)", op, "marketer", "ALLOW", src)
    meta["scope"]["social"] = social_nets

    # ------------------------------------------------------------------ ads: four adapters x operations
    ads = {}
    ADS_OPS = [("account_add", "marketer", "POST /accounts"), ("account_controls_and_activation", "admin", "PUT /accounts/{aid}/controls, POST /accounts/{aid}/activation"),
               ("create_paused_draft", "marketer", "POST /campaigns (wizard, all levels created PAUSED)"), ("validate", "marketer", "POST /campaigns/{rid}/validate"),
               ("request_submit_approval", "marketer", "POST /campaigns/{rid}/approvals {SUBMIT}"), ("approve_by_second_person", "approver", "POST /approvals/{apid}/decide (marketing.approve)"),
               ("submit_mutation", "marketer", "POST /campaigns/{rid}/submit (claim-first ledger, SIMULATED)"), ("request_resume_approval", "marketer", "POST /approvals {RESUME}"),
               ("resume", "marketer", "POST /campaigns/{rid}/resume (needs its own approval)"), ("pause", "marketer", "POST /campaigns/{rid}/pause"),
               ("edit_budget_new_version", "marketer", "POST /campaigns/{rid}/budget -> new version needs approval"), ("reconcile", "marketer", "POST /campaigns/{rid}/reconcile"),
               ("ledger_visible", "marketer", "GET /campaigns/{rid}/mutations"), ("failure_injection_then_retry", "marketer", "simulator POST /_control faults (rate|auth|perm|unknown|lost|partial)")]
    for p, ad_ in aa.ADAPTERS.items():
        ads[p] = {"objectives": list(aa.OBJECTIVES[p]), "levels": list(aa.LEVELS[p]), "validate_only": ad_.supports_validate_only,
                  "min_daily_budget": str(aa.MIN_DAILY[p][0]) if p in aa.MIN_DAILY else None}
        for op, who, src in ADS_OPS:
            add("ads", p, "campaign", op, who, "ALLOW", src)
        add("ads", p, "campaign", "self_approval_refused", "marketer", "DENY", "decide needs marketing.approve and a person other than the requester")
        add("ads", p, "campaign", "create_paused_draft", "restricted", "DENY", "POST /campaigns needs marketing.edit")
        add("ads", p, "campaign", "approve_by_second_person", "restricted", "DENY", "decide needs marketing.approve")
        add("ads", p, "campaign", "live_never_reached", "marketer", "ALLOW", "badge SIMULATED; live needs PROVIDER_EGRESS=live + ADS_LIVE_MUTATIONS + admin activation + approval")
    for p in aa.ADAPTERS:      # M52 R-B7..R-B10: creative formats, async assets, review states, Retry-After (driven by --domain ads-formats)
        for key, fm in cr.FORMATS[p].items():
            if not fm["built"]:
                add("ads", p, "campaign", f"format_{key}_disabled_in_ui", "marketer", "DISABLED_WITH_REASON", "GET /providers formats[].built=false", reason=fm["reason"], unsupported=True, not_built=True,
                    note="Shown as a disabled option and listed with the official reason.")
            elif key != cr.DEFAULT_FORMAT[p]:
                add("ads", p, "campaign", f"format_{key}_create_paused_draft", "marketer", "ALLOW", f"POST /campaigns spec.format={key}", note=fm["official"])
                add("ads", p, "campaign", f"format_{key}_two_person_approval_submit", "approver", "ALLOW", "approval by a second person, then POST /campaigns/{rid}/submit (paused)")
                add("ads", p, "campaign", f"format_{key}_cap_refused", "marketer", "DENY", "budget above the guardrail / caps is refused for every format")
        for kind, prov in cr.ASSET_KINDS.items():
            if prov == p:
                add("ads", p, "campaign", f"asset_{kind}_upload_poll_ready", "marketer", "ALLOW", "POST /accounts/{aid}/assets, GET /accounts/{aid}/assets/status until READY")
        if p in ("meta", "tiktok"):
            add("ads", p, "campaign", "review_pending_then_final", "marketer", "ALLOW", "POST /campaigns/{rid}/review: pending, then a final state")
            add("ads", p, "campaign", "review_rejection_reason_shown", "marketer", "ALLOW", "the provider's rejection reason is shown on the ad node")
        add("ads", p, "campaign", "rate_limit_retry_time_shown", "marketer", "ALLOW", "429: the wait the provider asked for is shown (seconds and clock time)")
        add("ads", p, "campaign", "reporting_sync_shown", "marketer", "ALLOW", "POST /accounts/{aid}/sync, then the Performance table on /dashboard/crm/ads (rows or the documented empty answer)")
    ads["linkedin"]["write_tier_note"] = "LinkedIn writes need LINKEDIN_ADS_ACCESS_TIER=standard; below that the UI keeps writes disabled with the reason."
    add("ads", "linkedin", "campaign", "write_below_standard_tier", "marketer", "DISABLED_WITH_REASON", "GET /providers write_tier_ok=false", unsupported=True,
        reason="LinkedIn Marketing API write access needs the Standard tier (development tier is read-only); the UI disables writes and says why.")
    add("ads", "google", "campaign", "validate_only", "marketer", "ALLOW" if aa.ADAPTERS["google"].supports_validate_only else "DISABLED_WITH_REASON", "adapter.supports_validate_only")
    meta["scope"]["ads"] = ads

    # ------------------------------------------------------------------ audience sync: provider x operations
    aud = {}
    AUD_OPS = [("create_sync_draft", "marketer", "POST /audience-sync"), ("preview_members", "marketer", "GET /{sid}/preview (hashed, consent only)"),
               ("request_approval", "marketer", "POST /{sid}/approvals"), ("approve_by_second_person", "approver", "POST /{sid}/decide"),
               ("sync", "marketer", "POST /{sid}/sync (SHA-256 hashed identifiers only)"), ("poll_status", "marketer", "POST /{sid}/poll"),
               ("reconcile_after_failure", "marketer", "POST /{sid}/reconcile (failure injection first)"), ("delete_remote_audience", "marketer", "DELETE /{sid}"),
               ("consent_withdrawal_removes_member", "marketer", "POST /consent-withdrawal"), ("suppression_count", "marketer", "GET /suppression/count")]
    for p, caps in ad.CAPS.items():
        aud[p] = {"operations": caps, "minimum": ad.MINIMUMS[p][0], "minimum_blocking": ad.MINIMUMS[p][1], "note": ad.NOTES.get(p)}
        for op, who, src in AUD_OPS:
            add("audience", p, "segment", op, who, "ALLOW", src)
        add("audience", p, "segment", "self_approval_refused", "marketer", "DENY", "can_approve false for the requester")
        add("audience", p, "segment", "create_sync_draft", "restricted", "DENY", "write needs marketing.edit")
        add("audience", p, "segment", "no_raw_pii_in_provider_calls", "marketer", "ALLOW", "simulator GET /_control/calls: only SHA-256 hashes")
        if caps["lookalike"]:
            add("audience", p, "segment", "platform_lookalike", "marketer", "ALLOW", "POST /lookalike")
        else:
            add("audience", p, "segment", "platform_lookalike", "marketer", "DISABLED_WITH_REASON", "GET /capabilities operations.lookalike=false", unsupported=True,
                reason=ad.NOTES.get(p) or "The provider API has no lookalike operation.", not_built="implemented" in (ad.NOTES.get(p) or ""))
        if caps["conversions"]:
            add("audience", p, "conversions", "conversion_upload", "marketer", "ALLOW", "POST /audiences/conversion-uploads/{provider}")
        else:
            add("audience", p, "conversions", "conversion_upload", "marketer", "DISABLED_WITH_REASON", "UI button disabled", unsupported=True, reason=ad.NOTES.get(p), not_built="implemented" in (ad.NOTES.get(p) or ""))
        if ad.MINIMUMS[p][1]:
            add("audience", p, "segment", "below_minimum_list_size_refused", "marketer", "DENY", "blocking minimum", note=ad.MINIMUMS[p][2])
    meta["scope"]["audience"] = aud

    # ------------------------------------------------------------------ Marketing Studio
    for op, who, expect, src in (("campaign_create_and_brief", "marketer", "ALLOW", "PUT /campaigns/{cid}/brief"), ("link_assets", "marketer", "ALLOW", "POST /campaigns/{cid}/links"),
                                 ("budget_request_over_cap_pending", "marketer", "ALLOW", "POST /campaigns/{cid}/budget (over the cap waits for finance)"),
                                 ("budget_requester_cannot_self_approve", "marketer", "DENY", "decide refuses the requester"),
                                 ("budget_approved_by_finance", "finance_approver", "ALLOW", "POST /budget-requests/{rid}/decide (finance approve via My Approvals)"),
                                 ("budget_decide_denied", "restricted", "DENY", "decide needs finance approve rights"), ("analytics_no_estimates", "marketer", "ALLOW", "GET /campaigns/{cid}/analytics")):
        add("studio", "marketing_studio", "campaign", op, who, expect, src)
    return cells, meta


def write(cells, meta, merged=False):
    counts = defaultdict(Counter)   # (domain, platform) -> status counts
    for c in cells:
        for e, st in c["cells"].items():
            counts[(c["domain"], c["platform"])][st] += 1
    totals = Counter()
    for c in cells:
        for st in c["cells"].values():
            totals[st] += 1
    data = {"generated_by": "backend/scripts/m52_social_ads_matrix.py", "meta": meta, "totals": dict(totals), "cell_count": sum(totals.values()), "rows": cells}
    (OUT / "SOCIAL_ADS_MATRIX.json").write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    L = ["# M52.S02.T046 social / advertising / audience acceptance matrix\n",
         "Generated by `backend/scripts/m52_social_ads_matrix.py` from the code (formats, adapters, capabilities, route tables). Machine-readable twin: `SOCIAL_ADS_MATRIX.json`. "
         "Executed by `frontend/e2e/social-ads-matrix.mjs` against the local provider simulators (`backend/scripts/m52_walk_sims.py`); nothing reaches a real provider.\n",
         "A cell is persona x platform x subject x operation x viewport x locale (desktop|mobile x en|tr). `expect`: ALLOW (works), DENY (refused with the stated reason), "
         "DISABLED_WITH_REASON (the provider's API has no such operation: the UI shows it disabled with the official reason and the alternative is manual export).\n",
         "## Personas\n", "| Persona | Login | Role | Rights |", "|---|---|---|---|"]
    for k, v in PERSONAS.items():
        L.append(f"| {k} | `{v['login']}` | `{v['role']}` | {v['rights']} |")
    L.append(f"\n## Totals\n\n{data['cell_count']} cells: " + ", ".join(f"{k} {v}" for k, v in sorted(totals.items())) + ("" if merged else " (statuses not merged yet)"))
    L.append("\n## Cells per platform and domain\n")
    L.append("| Domain | Platform | Rows | Cells | " + " | ".join(sorted({s for c in counts.values() for s in c})) + " |")
    sts = sorted({s for c in counts.values() for s in c})
    L.append("|---|---|---|---|" + "---|" * len(sts))
    rows_by = Counter((c["domain"], c["platform"]) for c in cells)
    for (d, p), c in sorted(counts.items()):
        L.append(f"| {d} | {p} | {rows_by[(d, p)]} | {sum(c.values())} | " + " | ".join(str(c.get(s, 0)) for s in sts) + " |")
    L.append("\n## Platform x operation (rows; each row has 4 environment cells)\n")
    ops = sorted({(c["domain"], c["operation"]) for c in cells})
    by = defaultdict(lambda: defaultdict(list))
    for c in cells:
        by[(c["domain"], c["platform"])][c["operation"]].append(c)
    for (d, p), opd in sorted(by.items()):
        L.append(f"\n### {d} / {p}\n")
        L.append("| Subject | Operation | Persona | Expect | Source | Status (d.en d.tr d.sw m.en m.tr m.sw) |\n|---|---|---|---|---|---|")
        for op, lst in sorted(opd.items()):
            for c in lst:
                s = " ".join(x[0] if x else "?" for x in (c["cells"][e] for e in ENVS))
                short = {"P": "P", "N": "n", "A": "A", "F": "F", "B": "B"}
                why = f" ({c['reason'][:90]})" if c.get("reason") else ""
                L.append(f"| {c['subject']} | {op} | {c['persona']} | {c['expect']}{why} | {c['source'][:70]} | {' '.join(c['cells'][e] for e in ENVS)} |")
    (OUT / "SOCIAL_ADS_MATRIX.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    return data


def merge(cells):
    res = OUT / "results" / "social_ads"
    n = 0
    if not res.exists():
        return 0
    allres = {}
    def order(f):   # runs restricted to one network (…-<nets>.json) are targeted re-runs: they replace the broad runs, then the newest wins
        rest = f.stem.split("-")[3:]
        return (any(x != "ops" for x in rest), json.loads(f.read_text(encoding="utf-8")).get("updated", ""))
    docs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(res.glob("*.json"), key=order)]
    for d in docs:    # a later targeted run of the same cell replaces an earlier one
        allres.update(d.get("cells", {}))
    for c in cells:
        for e in ENVS:
            r = allres.get(f"{c['id']}|{e}")
            if r and c["cells"][e] != "NOT_APPLICABLE":
                c["cells"][e] = "NOT_BUILT_DISABLED" if c.get("not_built") and r["status"] == "PASS" else r["status"]   # a correctly disabled control is not a passed feature
                c.setdefault("evidence", {})[e] = {k: r.get(k) for k in ("reason", "shot", "clicks", "requests", "ui_status")}
                n += 1
    return n


if __name__ == "__main__":
    cells, meta = build()
    merged = "--merge" in sys.argv
    if merged:
        print("merged", merge(cells), "cells")
    d = write(cells, meta, merged)
    print(d["cell_count"], "cells", d["totals"])
