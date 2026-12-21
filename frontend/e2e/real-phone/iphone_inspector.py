"""Real-phone test, iPhone, without Safari Remote Automation: drives the phone's own Safari over USB through the Web Inspector
service (pymobiledevice3; Windows + Apple Devices app, no Mac). The page is driven from inside: fields are filled the way the
browser fills them (native value setter + input/change events, which React reads), buttons get a DOM click, and screenshots are
Safari's own rendering of the visible page (Page.snapshotRect), not the whole phone screen. Remote Automation is not needed;
on the owner's iPhone it was switched off after Safari automation sessions twice disturbed other apps.
Synthetic data only: ERP persona m52_owner on the disposable m52_walk DB; POVU CONNECT partner shop from the M54 orders fixture.
    iPhone: Settings > Apps > Safari > Advanced > Web Inspector on; trusted to this computer; LAN test CA trusted.
    ERP_URL=https://<lan-ip>:3443 CONNECT_URL=https://<lan-ip>:8443 OUT=<dir> ERP_LOG=<backend log> PHONE="0700 555 302"
    SFX=<fixture suffix> PARTNER_HEX=<portal user id hex> CONNECT_RP_B_PW=.. M52_PERSONA_PASSWORD=.. M52_PERSONA_TOTP_SEED=..
    python e2e/real-phone/iphone_inspector.py
"""
import asyncio
import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import struct
import subprocess
import time
import urllib.request
from pathlib import Path

from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.webinspector import SAFARI, WebinspectorService, WirTypes

E = os.environ
ERP, CONNECT, OUT = E["ERP_URL"], E["CONNECT_URL"], Path(E["OUT"])
PW, SEED = E["M52_PERSONA_PASSWORD"], E["M52_PERSONA_TOTP_SEED"]
OUT.mkdir(parents=True, exist_ok=True)
ROOT = Path(__file__).resolve().parents[3]
CAT = json.loads((ROOT / "frontend/src/lib/i18n/messages/staff_ui.json").read_text(encoding="utf-8"))
API_CAT = json.loads((ROOT / "frontend/src/lib/i18n/messages/backend_messages.json").read_text(encoding="utf-8"))
CX = {m[0]: {"en": m[1], "sw": m[2], "tr": m[3]} for m in re.findall(
    r'"([\w.]+)": \{ en: "([^"]*)", sw: "([^"]*)", tr: "([^"]*)" \}', (ROOT / "connect/app/src/i18n.ts").read_text(encoding="utf-8"))}
LOC = {"erp": "en", "cx": "en"}


def L(s):
    return CAT.get(LOC["erp"], {}).get(s, s)


def T(k):
    return CX.get(k, {}).get(LOC["cx"], k)


def totp(seed):
    key = base64.b32decode(seed.upper() + "=" * (-len(seed) % 8))
    h = hmac.new(key, struct.pack(">Q", int(time.time() // 30)), hashlib.sha1).digest()
    o = h[-1] & 15
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def sql(q):
    return subprocess.run(["docker", "exec", "m49-gate-pg", "psql", "-U", "postgres", "-d", "m52_walk", "-At", "-c", q],
                          capture_output=True, text=True, check=True).stdout.strip()


def mx(token, method, path, body=None):
    """Matrix client API of the test homeserver, from the laptop (person B)."""
    req = urllib.request.Request("http://localhost:8448" + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"{}")


# finds a control the way a person names it: by its label, placeholder, button text / accessible name, or a CSS selector
FIND = """(kind, text, idx) => { const root = document.querySelector('[role=dialog]') || document; let all = [];
if (kind === 'label') { for (const l of root.querySelectorAll('label')) { const own = [...l.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join('').replace('*', '').trim();
    if (own === text || l.textContent.replace('*', '').trim() === text) { const c = l.querySelector('input,select,textarea') || (l.htmlFor ? document.getElementById(l.htmlFor) : l.parentElement.querySelector('input,select,textarea')); if (c) all.push(c); } } }
else if (kind === 'placeholder') all = [...root.querySelectorAll('[placeholder]')].filter((e) => e.placeholder === text);
else if (kind === 'aria') all = [...root.querySelectorAll('[aria-label]')].filter((e) => e.getAttribute('aria-label') === text);
else if (kind === 'button') all = [...root.querySelectorAll('button,[role=button],[role=tab]')].filter((b) => b.textContent.trim() === text || b.getAttribute('aria-label') === text);
else all = [...root.querySelectorAll(text)];
return all.filter((e) => e.getClientRects().length)[idx || 0] || null; }"""
FILL = """(el, v) => { el.scrollIntoView({block: 'center'}); el.focus();
const proto = el.tagName === 'SELECT' ? HTMLSelectElement.prototype : el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
const val = el.tagName === 'SELECT' && v === '#1' ? el.options[1].value : v;
Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, val);
el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true})); return el.value; }"""


async def main():
    lockdown = await create_using_usbmux()
    device = {"model": lockdown.all_values.get("ProductType"), "ios": lockdown.all_values.get("ProductVersion"),
              "driver": "Web Inspector (no Remote Automation)"}
    results, n = [], 0
    ins = WebinspectorService(lockdown=lockdown)
    await ins.connect()
    cur = {"s": None}

    async def loaded(prefix, timeout=45):
        """Wait until the page is at prefix and loaded. One inspector session per page: it follows Safari's page target across
        loads by itself (Target.didCommitProvisionalTarget), and a second session on the same page is not answered."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                if await js(f"location.href.startsWith({json.dumps(prefix)}) && document.readyState === 'complete'"):
                    return
            except (asyncio.TimeoutError, TimeoutError):
                pass
            await asyncio.sleep(1)
        raise TimeoutError(f"Safari did not load {prefix}")

    async def js(expr):
        return await asyncio.wait_for(cur["s"].runtime_evaluate(expr, return_by_value=True), 20)

    async def goto(url):
        try:
            await js(f"setTimeout(() => {{ location.href = {json.dumps(url)}; }}, 50); 1")
        except (asyncio.TimeoutError, TimeoutError):
            pass
        await asyncio.sleep(2)
        await loaded(url.split("#")[0].rstrip("/"))

    async def find(kind, text, idx=0, timeout=45):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if await js(f"!!({FIND})({json.dumps(kind)}, {json.dumps(text)}, {idx})"):
                return (kind, text, idx)
            await asyncio.sleep(0.7)
        raise TimeoutError(f"{kind} {text!r} not found")

    async def fill(kind, text, value, idx=0):
        await find(kind, text, idx)
        return await js(f"({FILL})(({FIND})({json.dumps(kind)}, {json.dumps(text)}, {idx}), {json.dumps(value)})")

    async def click(kind, text, idx=0):
        await find(kind, text, idx)
        await js(f"(() => {{ const e = ({FIND})({json.dumps(kind)}, {json.dumps(text)}, {idx}); e.scrollIntoView({{block: 'center'}}); e.click(); return true; }})()")

    async def text_wait(needle, timeout=45):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if await js(f"document.body.innerText.includes({json.dumps(needle)})"):
                return
            await asyncio.sleep(0.7)
        raise TimeoutError(f"text {needle!r} not shown")

    async def url_wait(rx, timeout=60):
        t0 = time.time()
        while time.time() - t0 < timeout:
            u = await js("location.href")
            if re.search(rx, u or ""):
                return u
            await asyncio.sleep(0.7)
        raise TimeoutError(f"url {rx} not reached")

    async def snap(path):
        w, h = await js("[innerWidth, innerHeight]")
        r = await asyncio.wait_for(cur["s"].send_and_receive({"method": "Page.snapshotRect", "params": {
            "x": 0, "y": 0, "width": w, "height": h, "coordinateSystem": "Viewport"}}), 20)
        m = json.loads(r["params"]["message"]) if "params" in r else r
        path.write_bytes(base64.b64decode(m["result"]["dataURL"].split(",", 1)[1]))

    async def step(name, fn):
        nonlocal n
        t0 = time.time()
        try:
            detail, status = await asyncio.wait_for(fn(), 150) or "", "PASS"
        except Exception as e:  # noqa: BLE001 - every failure is recorded with the phone's page as it was
            detail, status = f"{type(e).__name__}: {e}"[:300], "FAIL"
        n += 1
        print(status, name, detail, flush=True)
        f = f"{n:02d}_{name}.png"
        try:
            await snap(OUT / f)
        except Exception:  # noqa: BLE001
            f = None
        results.append({"step": name, "status": status, "detail": detail, "ms": int((time.time() - t0) * 1000), "shot": f})

    tag = "PH-IOS-" + format(int(time.time() * 1000), "X")[-8:]
    st = {}

    async def erp_login():
        await goto(f"{ERP}/login")
        if "/login" not in await js("location.href"):   # still signed in from an earlier run: sign out first
            await js("fetch('/api/v1/auth/logout', {method: 'POST', credentials: 'include'}).then(() => 1)")
            await asyncio.sleep(2)
            await goto(f"{ERP}/login")
        await fill("css", "[data-testid=login-username]", "m52_owner")
        await fill("css", "[data-testid=login-password]", PW)
        await click("css", "[data-testid=login-submit]")
        u = await url_wait(r"/auth/2fa|/dashboard")
        if "/auth/2fa" in u:
            await fill("css", "#code", totp(SEED))
            await click("css", "form button[type=submit]")
            await url_wait(r"/dashboard$|/dashboard\?")
        await asyncio.sleep(2)
        LOC["erp"] = await js("document.documentElement.lang || 'en'")
        return f"signed in with password + authenticator code, app language {LOC['erp']}"

    async def erp_layout():
        w = await js("[innerWidth, document.documentElement.scrollWidth, navigator.maxTouchPoints, navigator.userAgent]")
        if w[1] > w[0] + 1:
            raise AssertionError(f"page wider than the screen: {w[1]} > {w[0]}")
        device["user_agent"] = w[3]
        queue = "Orders waiting for confirmation"   # a "my work today" item: an English text from the API, shown in the app's language
        shown = API_CAT.get(LOC["erp"], {}).get(queue, queue)
        await text_wait(shown, 30)
        if LOC["erp"] != "en" and queue in await js("document.body.innerText"):
            raise AssertionError(f"dashboard work item still in English: {queue!r}")
        return f"viewport {w[0]} px, no horizontal overflow, touch points {w[2]}; work item shown as {shown!r}"

    async def erp_orders():
        await goto(f"{ERP}/dashboard/sales/orders")
        await find("button", L("+ New Order"))
        await find("css", "tbody tr")
        return f"{await js('document.querySelectorAll(\"tbody tr\").length')} order rows shown"

    async def erp_create():
        await click("button", L("+ New Order"))
        await fill("label", L("Order No"), tag)
        await fill("label", L("Customer"), "#1")
        await fill("label", L("Requested Delivery"), (dt.date.today() + dt.timedelta(days=7)).isoformat())
        await fill("label", L("Notes"), f"Real phone {device['model']}")
        await fill("css", ".bg-gray-50 select", "#1")
        await fill("placeholder", L("Qty"), "2")
        await fill("placeholder", L("Unit Price"), "150")
        await click("button", L("Create"))
        t0 = time.time()
        while await js("!!document.querySelector('[role=dialog]')"):
            if time.time() - t0 > 30:
                raise TimeoutError("dialog did not close")
            await asyncio.sleep(0.7)
        row, t0 = "", time.time()
        while not row and time.time() - t0 < 20:   # the dialog closes as the request goes out; the row follows the response
            row = sql(f"select order_no || ' ' || status || ' ' || coalesce(notes,'') from sales_orders where order_no = '{tag}'")
            if not row:
                await asyncio.sleep(1)
        if not row:
            raise AssertionError(f"order {tag} not found in the database")
        return f"database row: {row}"

    async def erp_listed():
        await goto(f"{ERP}/dashboard/sales/orders")
        await text_wait(tag, 60)
        return f"{tag} listed"

    async def cx_sign_in():
        await goto(f"{CONNECT}/")
        await js("localStorage.clear(); indexedDB.databases && indexedDB.databases().then((d) => d.forEach((x) => indexedDB.deleteDatabase(x.name))); 1")
        await asyncio.sleep(1)
        await goto(f"{CONNECT}/")
        LOC["cx"] = await js("document.documentElement.lang || 'en'")
        await click("button", T("login.phone"))
        before = Path(E["ERP_LOG"]).stat().st_size
        await fill("label", T("login.phone_number"), E["PHONE"])
        await click("button", T("login.send_code"))
        code, t0, last = None, time.time(), re.sub(r"\D", "", E["PHONE"])[-3:]
        while not code and time.time() - t0 < 30:   # the ERP's local SMS sink (its log); the code is never printed
            with open(E["ERP_LOG"], "rb") as fh:
                fh.seek(before)
                hits = re.findall(rf"\[DEV OTP SMS\] To=\S*{last} OTP=(\d{{6}})", fh.read().decode("utf-8", "replace"))
            code = hits[-1] if hits else None
            if not code:
                await asyncio.sleep(1)
        if not code:
            raise AssertionError("no SMS code reached the local SMS sink")
        await fill("label", T("login.code"), code)
        await click("button", T("login.submit"))
        await find("button", T("tab.orders"), timeout=60)
        return f"partner signed in by SMS code in Safari, app language {LOC['cx']}"

    async def cx_orders():
        await click("button", T("tab.orders"))
        await click("button", T("orders.new"))
        await fill("aria", T("orders.search"), E["SFX"])
        await text_wait("POVU Safi dish liquid 500 ml")
        body = await js("document.body.innerText")
        if not re.search(r"150[.,]00", body) or not re.search(r"220[.,]00", body):
            raise AssertionError("account prices KES 150 / 220 not shown")
        await fill("label", T("orders.qty"), "12", 0)   # sorted by name: AllClean, Safi
        await fill("label", T("orders.qty"), "40", 1)
        await text_wait(f"{T('orders.cart')} (2)")
        await click("button", T("orders.review"))
        await text_wait(T("orders.reviewTitle"))
        if not re.search(r"8[.,]?640[.,]00", await js("document.body.innerText")):
            raise AssertionError("server quote total KES 8,640.00 not shown")
        await click("button", T("orders.submit"))
        await text_wait(T("orders.placed"))
        placed = re.search(r"WEB-[0-9A-Z-]+", await js("document.body.innerText")).group(0)
        row = sql(f"select order_no || ' ' || status || ' ' || (select count(*) || ' lines, value KES ' || sum(l.ordered_quantity * l.unit_price) "
                  f"from so_lines l where l.so_id = o.id) from sales_orders o where order_no = '{placed}'")
        if not row:
            raise AssertionError(f"order {placed} not found in the ERP database")
        st["placed"] = placed
        return f"catalogue with account prices, quote KES 8,640.00, order placed; database row: {row}"

    async def cx_my_orders():
        await click("button", T("orders.mine"))
        await text_wait(st["placed"])
        return f"{st['placed']} listed under {T('orders.mine')}"

    async def cx_chat():
        b = mx(None, "POST", "/_matrix/client/v3/login", {"type": "m.login.password", "identifier": {"type": "m.id.user", "user": "povu-rp-b"},
                                                         "password": E["CONNECT_RP_B_PW"], "initial_device_display_name": "laptop (test B)"})
        me = f"@p-{E['PARTNER_HEX']}:" + b["user_id"].split(":", 1)[1]
        try:
            room = mx(b["access_token"], "POST", "/_matrix/client/v3/createRoom", {"invite": [me], "is_direct": True, "preset": "private_chat"})["room_id"]
            await click("button", T("tab.chats") if "tab.chats" in CX else T("tab.orders"))
            await find("css", "li.invite", timeout=60)
            await js(f"(() => {{ const b = [...document.querySelectorAll('li.invite button')].find((x) => x.textContent.trim() === {json.dumps(T('chats.accept'))}); b.click(); return true; }})()")
            t0 = time.time()   # accepting joins the room; it then moves from the invitations to the chat list
            while await js("document.querySelectorAll('li.invite').length") and time.time() - t0 < 30:
                await asyncio.sleep(0.7)
            await text_wait("povu-rp-b")   # chats are newest first: the first chat with B is the one just joined
            await js("[...document.querySelectorAll('button.chat-row')].find((x) => x.innerText.includes('povu-rp-b')).click(); 1")
            text = f"Habari from the iPhone {tag}"
            await fill("css", "textarea", text)
            await click("button", T("chat.send"))
            t0 = time.time()
            while time.time() - t0 < 30:
                m = mx(b["access_token"], "GET", f"/_matrix/client/v3/rooms/{urllib.request.quote(room)}/messages?dir=b&limit=10")
                hit = [e for e in m["chunk"] if e.get("sender") == me and e["type"] in ("m.room.message", "m.room.encrypted")]
                if hit:
                    kind = "text" if hit[0]["type"] == "m.room.message" else "end-to-end encrypted"
                    reply = f"Asante, received on the laptop {tag}"
                    mx(b["access_token"], "PUT", f"/_matrix/client/v3/rooms/{urllib.request.quote(room)}/send/m.room.message/{tag}r", {"msgtype": "m.text", "body": reply})
                    await text_wait(reply, 30)
                    return f"invitation accepted; message from the iPhone reached B ({kind}); B's reply shown on the iPhone"
                await asyncio.sleep(1)
            raise AssertionError("the iPhone's message did not reach the server")
        finally:
            try:
                mx(b["access_token"], "POST", "/_matrix/client/v3/logout", {})
            except Exception:  # noqa: BLE001
                pass

    try:
        await asyncio.wait_for(ins.open_app(SAFARI, 10), 30)
        pages = [ap for ap in await asyncio.wait_for(ins.get_open_application_pages(3), 20)
                 if ap.application.bundle == SAFARI and ap.page.type_ == WirTypes.WEB_PAGE]
        if not pages:
            raise SystemExit("no Safari page to drive: open any page in Safari once")
        cur["s"] = await asyncio.wait_for(ins.inspector_session(pages[0].application, pages[0].page), 20)
        await asyncio.wait_for(cur["s"].runtime_enable(), 15)
        print("inspector attached", flush=True)
        for name, fn in [("erp_login_password_2fa", erp_login), ("erp_dashboard_mobile_layout", erp_layout), ("erp_orders_list", erp_orders),
                         ("erp_order_create", erp_create), ("erp_order_visible_in_list", erp_listed),
                         ("connect_partner_phone_sign_in", cx_sign_in), ("connect_orders_catalogue_quote_place", cx_orders),
                         ("connect_order_in_my_orders", cx_my_orders), ("connect_chat_with_laptop", cx_chat)]:
            await step(name, fn)
    finally:
        await ins.close()
    (OUT / "results.json").write_text(json.dumps({"device": device, "erp": ERP, "connect": CONNECT,
                                                  "at": dt.datetime.now(dt.timezone.utc).isoformat(), "results": results}, indent=1), encoding="utf-8")
    bad = sum(r["status"] != "PASS" for r in results)
    print(f"TOTAL {len(results) - bad} PASS / {bad} FAIL ({device['model']}, iOS {device['ios']})", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
