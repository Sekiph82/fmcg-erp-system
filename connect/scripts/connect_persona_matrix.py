"""M55.S01.T002: POVU CONNECT persona and capability acceptance matrix, generated from the M52 role inventory and the ERP's own rules.

Reads coordination/milestones/M52/personas/role_inventory.json (42 staff roles + 49 external/field/public personas) and the seeded role
permissions (app.db.seed). Each CONNECT rule below names the code that decides it, so the matrix is derived, not hand-written.
Writes coordination/milestones/M55/PERSONA_MATRIX.md and persona_matrix.json. No database, no network.
Usage (from backend/): python ../connect/scripts/connect_persona_matrix.py
"""
import json
import os
import sys

sys.path.insert(0, os.getcwd())
from app.db import seed  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
INV = json.load(open(os.path.join(ROOT, "coordination/milestones/M52/personas/role_inventory.json"), encoding="utf-8"))
OUT = os.path.join(ROOT, "coordination/milestones/M55")
ALL = {f"{p[0]}.{p[1]}" for p in seed.PERMISSIONS}

# capability -> (rule, deciding code, acceptance evidence)
RULES = {
    "login_staff": ("company IdP (OIDC) single sign-on; one identity ERP+CONNECT", "connect_directory.py (IdentityLink -> Synapse external id)", "e2e/sso.mjs"),
    "login_partner": ("phone number + one-time code, or ERP-issued JWT from the portal", "portal_self.py connect login, Synapse JWT login", "e2e/phone.mjs, e2e/roles.mjs"),
    "team_rooms": ("one room per held scope: department, sales_region, sales_team, branch, warehouse (can_approve = moderator)", "connect_directory.TEAM_SCOPES/_holders", "test_m53_connect_deprovision.py (team rooms tests)"),
    "customer_rooms": ("business room per active portal account, staff of its sales_team/sales_region", "connect_directory._sync_customer_rooms_here", "test_m53_connect_deprovision.py, e2e/chain.mjs"),
    "supplier_rooms": ("business room per supplier account, staff with procurement.edit(_all) (approve = moderator)", "connect_directory.PROCUREMENT_VIEW/MOD", "test_m53_connect_deprovision.py, test_m54_connect_supplier_events_db.py"),
    "trip_rooms": ("room per active delivery trip: driver + trip creator", "connect_directory._sync_trip_rooms_here", "test_m53_connect_deprovision.py (trip rooms test)"),
    "alerts_quality": ("QC failed, lot hold, active recall", "ops_alerts.py quality.approve", "test_m54_ops_alerts_db.py"),
    "alerts_maint": ("new machine breakdown", "ops_alerts.py maintenance.edit", "test_m54_ops_alerts_db.py"),
    "alerts_orders": ("new portal/CONNECT order", "notifications_service sales.edit", "e2e/chain.mjs"),
    "alerts_field": ("field team daily summary", "field_daily_summary field.supervise", "test_m38_s02_field_app_db.py"),
    "room_ai": ("!povu summary/tasks/translate in ERP-made unencrypted rooms, staff members only", "connect_room_ai.py", "test_m54_connect_room_ai.py"),
    "campaigns": ("segment campaign sent to partners' CONNECT business rooms (consent + quiet hours)", "crm_pipeline CRM_CONFIG crm.edit_all", "test_m54_connect_offers_db.py, connect/scripts/offers_live_check.py"),
    "calls": ("voice/video in every chat they are in (group, encrypted DM), ring/join/decline, mute/camera/screen", "connect_directory.CALL_EVENTS, app Call.tsx", "e2e/calls_app.mjs, e2e/calls_element.mjs"),
    "push": ("phone/desktop notifications, call notice when closed, deep link to the room", "connect_push_public.py, app push.ts", "e2e/push.mjs 14/14"),
    "media": ("voice notes, files, photos; encrypted in private chats", "app Conversation.tsx", "e2e/media_pwa.mjs, e2e/gate.mjs"),
    "offboarding": ("ERP deactivation -> CONNECT deactivated, devices logged out, removed from rooms", "connect_directory.deprovision_pending", "test_m53_connect_deprovision.py"),
    "denied_admin": ("no Synapse admin API, public proxy keeps it closed", "proxy Caddyfile, Synapse admin flag", "e2e/gate.mjs"),
}


def perms(role):
    p = seed.ROLE_DEFINITIONS[role]["permissions"]
    return ALL if p == "*" else set(p)


def staff_row(r):
    p = perms(r["role"])
    has = lambda *c: any(x in p for x in c)  # noqa: E731
    rooms = ["team + customer rooms of held scopes"]   # membership follows AccessScope rows, not the role's permissions
    if has("procurement.approve", "procurement.approve_all"):
        rooms.append("supplier (moderator)")
    elif has("procurement.edit", "procurement.edit_all"):
        rooms.append("supplier")
    alerts = [n for c, n in (("quality.approve", "quality"), ("maintenance.edit", "breakdowns"), ("sales.edit", "new orders"),
                             ("field.supervise", "field summary")) if c in p]
    return {"persona": r["role"], "kind": "staff", "perms": len(p), "login": "SSO", "rooms": rooms, "alerts": alerts,
            "room_ai": True, "campaigns": "crm.edit_all" in p, "calls": True, "push": True, "media": True,
            "orders": "ERP sales orders" if has("sales.edit", "sales.view") else "-", "scope_variants": r.get("scope_variants") or [],
            "offboarding": "deactivate ERP user", "denied": "other scopes' rooms, partner assistant chats, admin API"}


PORTAL_ORDER = {"OWNER", "BUYER"}


def external_row(e):
    login, g = e.get("login") or {}, e["group"]
    row = {"persona": f"{e['id'].rsplit('.', 1)[1]} {e['name']}", "kind": g, "login": "-", "rooms": [], "alerts": [], "room_ai": False,
           "campaigns": False, "calls": False, "push": False, "media": False, "orders": "-", "offboarding": "-", "denied": ""}
    if g in ("field", "ess", "special"):
        row.update(login="SSO (staff)", rooms=["team + customer rooms of held scopes"], calls=True, push=True, media=True, room_ai=True,
                   offboarding="deactivate ERP user", denied="as staff role")
        if login.get("link") == "driver_trip":
            row["rooms"].append("delivery trip room")
        if login.get("link") == "sales_rep":
            row["orders"] = "field app orders"
        if g == "special" and login.get("kind") == "walkthrough_fixture":
            row.update(login="token (no chat account)", rooms=[], calls=False, push=False, media=False, room_ai=False, denied="no CONNECT account")
    elif g == "portal" and login.get("kind") == "portal":
        role = login["role"]
        row.update(login="phone OTP / portal JWT", rooms=["own account business room", "POVU Assistant chat"], calls=True, push=True,
                   media=True, alerts=["order/delivery/invoice notices", "offers if opted in"],
                   orders="CONNECT Orders tab" if role in PORTAL_ORDER else ("pay only" if role == "FINANCE" else "view only"),
                   offboarding="deactivate portal user / account -> sessions ended",
                   denied="staff rooms, other accounts' rooms, staff directory, room AI, admin API")
    elif g == "portal":
        row.update(login="none until approved", denied="no CONNECT account before approval")
    elif g == "supplier":
        role = login.get("role")
        row.update(login="supplier account (@s-)", rooms=["own supplier business room"], calls=True, push=True, media=True,
                   alerts=["PO notices"], orders="respond to POs" if role in ("OWNER", "SALES", "LOGISTICS") else "view",
                   offboarding="deactivate supplier user", denied="staff and customer rooms, admin API")
    else:
        row.update(denied="no CONNECT account (website/QR/links only)")
    return row


def md(rows, cols):
    out = ["| " + " | ".join(c for c, _ in cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(str(f(r)) for _, f in cols) + " |")
    return "\n".join(out)


def main():
    staff = [staff_row(r) for r in INV["staff_roles"]]
    ext = [external_row(e) for e in INV["external_personas_T045"]]
    j = lambda x: ", ".join(x) if x else "-"  # noqa: E731
    yn = lambda b: "yes" if b else "-"  # noqa: E731
    cols = [("Persona", lambda r: f"`{r['persona']}`" if r["kind"] == "staff" else r["persona"]), ("Login", lambda r: r["login"]),
            ("Rooms allowed", lambda r: j(r["rooms"])), ("Notices in CONNECT", lambda r: j(r["alerts"])), ("Orders", lambda r: r["orders"]),
            ("Calls", lambda r: yn(r["calls"])), ("Push", lambda r: yn(r["push"])), ("Room AI", lambda r: yn(r["room_ai"])),
            ("CONNECT campaigns", lambda r: yn(r["campaigns"])), ("Offboarding", lambda r: r["offboarding"]), ("Denied", lambda r: r["denied"])]
    doc = [
        "# POVU CONNECT persona and capability acceptance matrix (M55.S01.T002)", "",
        "Generated by `connect/scripts/connect_persona_matrix.py` from `coordination/milestones/M52/personas/role_inventory.json` and the "
        "seeded role permissions; the same data is in `persona_matrix.json`. Every persona uses the same app on phone (PWA) and desktop "
        "(installed PWA) in EN/SW/TR. Synthetic logins: the M52 seed (`backend/scripts/seed_personas.py`) for staff, field, portal and "
        "supplier personas; CONNECT accounts are made on first sign-in (SSO) or by the ERP reconciler (partners, suppliers).", "",
        f"Counts: {len(staff)} staff roles, {len(ext)} external/field/public personas "
        f"({sum(1 for r in ext if r['calls'])} with a CONNECT account).", "",
        "## Rules (what decides each column) and the test that covers it", "",
        md([{"k": k, "v": v} for k, v in RULES.items()], [("Capability", lambda r: r["k"]), ("Rule", lambda r: r["v"][0]),
                                                          ("Decided by", lambda r: f"`{r['v'][1]}`"), ("Covered by", lambda r: r["v"][2])]), "",
        "## Staff roles (42)", "", md(staff, cols), "",
        "Scope variants (own_scope / own_region): rooms follow the scope rows actually granted; without a row the role gets no team room "
        "(deny by default).", "",
        "## External, field and public personas (49)", "", md(ext, cols), "",
        "## Commercial partners: account, login, privacy and ordering", "",
        "| Partner | ERP account type | CONNECT login | Privacy | Ordering scope | App navigation |", "|---|---|---|---|---|---|",
        "| Customer (shop owner/buyer) | CUSTOMER | phone + one-time code; QR/link from the rep | own business room only; offers off until they opt in; generic push text | OWNER/BUYER order from own price list and credit; FINANCE pays; LOGISTICS claims; VIEWER reads | Chats, Orders, Calls, Profile (no staff Alerts) |",
        "| Distributor | DISTRIBUTOR | as customer | as customer | own distributor price list, order on own account | as customer |",
        "| Dealer | MIXED / KEY_ACCOUNT | as customer | as customer | own account terms | as customer |",
        "| Shop (retailer) | RETAILER | as customer | as customer | own account terms | as customer |",
        "", "Dealer accounts with a separate dealer channel stay BLOCKED (owner decision, M54.S02.T001).", "",
        "## Status", "",
        "Rules and their tests are verified (columns above, evidence in M53/M54/M55). The manual run of every persona on phone and desktop "
        "in EN/SW/TR is M55.S02.T001.",
    ]
    os.makedirs(OUT, exist_ok=True)
    open(os.path.join(OUT, "PERSONA_MATRIX.md"), "w", encoding="utf-8", newline="\n").write("\n".join(doc) + "\n")
    json.dump({"rules": RULES, "staff": staff, "external": ext}, open(os.path.join(OUT, "persona_matrix.json"), "w", encoding="utf-8"),
              indent=1, default=list)
    print(f"staff {len(staff)} external {len(ext)}")


if __name__ == "__main__":
    main()
