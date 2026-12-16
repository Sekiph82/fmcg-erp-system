"""M60.G4 channels for the common data sync: Excel/CSV files, Google Sheets, SFTP file drops (accountant / dealer software).

* Files: template download and ERP export as CSV or .xlsx for every target; upload (CSV, .xlsx, JSON) with a validation report
  (missing/unknown columns, row errors) before anything is written. .xlsx is read and written here with zipfile + lxml (no extra
  dependency); dates typed in Excel (serial numbers with a date format) are turned into ISO dates; formulas are never evaluated and
  exported text that would be run as a formula by a spreadsheet is neutralised with a leading apostrophe.
* Google Sheets: Sheets API v4 with a service account (JWT bearer, RS256). `api_base`/`token_uri` can point at a local mock; the
  traffic goes through provider_client, so the egress rules (PROVIDER_EGRESS) apply.
* SFTP: the connector logic (pick files by pattern, process oldest first, move to processed/failed, atomic .part upload) works on a
  small `Remote` interface. The SSH transport is paramiko, imported lazily: until that package is installed the channel refuses
  with a clear message. A pinned host-key fingerprint is mandatory (no trust-on-first-use).
* A sync is bound to a channel through its options {channel_id, path, format, full_snapshot}; credentials are encrypted at rest and
  never returned.
"""
from __future__ import annotations

import asyncio
import csv
import fnmatch
import io
import json
import re
import time
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from urllib.parse import quote

MAX_FILE_BYTES = 10_000_000
MAX_ROWS = 50_000
MAX_UNZIPPED = 60_000_000
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


class ChannelError(Exception):
    def __init__(self, status: int, msg: str, code: Optional[str] = None):
        super().__init__(msg)
        self.status = status
        self.code = code                # machine-readable reason (SFTP: AUTH_FAILED, HOST_KEY_MISMATCH, CONNECT_FAILED, TIMEOUT)


# ── cell formatting ──────────────────────────────────────────────────────────

def plain(v: Any) -> Any:
    """A value as a file cell: numbers stay numbers, dates ISO text, enums their value."""
    v = getattr(v, "value", v)
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v, default=str)
    return v


def _safe_text(s: str) -> str:
    return "'" + s if s.startswith(FORMULA_START) else s


def _num_text(v: Decimal | int | float) -> str:
    if isinstance(v, Decimal):
        return format(v.normalize(), "f")
    return str(v)


# ── CSV / XLSX writing ───────────────────────────────────────────────────────

def write_csv(headers: list[str], rows: list[list[Any]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    for r in rows:
        w.writerow([_num_text(c) if isinstance(c, (Decimal, int, float)) and not isinstance(c, bool) else _safe_text(str(c)) for c in r])
    return ("﻿" + buf.getvalue()).encode("utf-8")        # BOM: Excel opens UTF-8 CSV correctly


def _col(n: int) -> str:
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _esc(s: str) -> str:
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _sheet_xml(headers: list[str], rows: list[list[Any]]) -> str:
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>']
    for ri, row in enumerate([headers, *rows], start=1):
        out.append(f'<row r="{ri}">')
        for ci, c in enumerate(row):
            ref = f"{_col(ci)}{ri}"
            if isinstance(c, (Decimal, int, float)) and not isinstance(c, bool):
                out.append(f'<c r="{ref}"><v>{_num_text(c)}</v></c>')
            elif c in (None, ""):
                continue
            else:
                out.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{_esc(_safe_text(str(c)))}</t></is></c>')
        out.append("</row>")
    out.append("</sheetData></worksheet>")
    return "".join(out)


def write_xlsx(sheets: list[tuple[str, list[str], list[list[Any]]]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        n = len(sheets)
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                             for i in range(1, n + 1)) + "</Types>")
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{_esc(name)[:31]}" sheetId="{i}" r:id="rId{i}"/>' for i, (name, _h, _r) in enumerate(sheets, 1))
                   + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
                             for i in range(1, n + 1)) + "</Relationships>")
        for i, (_name, h, r) in enumerate(sheets, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", _sheet_xml(h, r))
    return buf.getvalue()


# ── XLSX reading ─────────────────────────────────────────────────────────────

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
       "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
       "p": "http://schemas.openxmlformats.org/package/2006/relationships"}
_BUILTIN_DATE_FMTS = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | set(range(50, 59))


def _xml(data: bytes):
    from lxml import etree
    return etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, load_dtd=False))


def _is_date_format(code: str) -> bool:
    code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code or "")
    return bool(re.search(r"[dmyhs]", code, re.I)) and not re.search(r"0\.0|#", code)


def _serial_to_text(serial: float, with_time: bool) -> str:
    base = datetime(1899, 12, 30)
    d = base + timedelta(days=float(serial))
    return d.isoformat(timespec="seconds") if with_time and (serial % 1) else d.date().isoformat()


def read_xlsx(data: bytes, sheet_no: int = 0) -> list[list[str]]:
    """A worksheet (the first by default) as rows of text. Formulas are not evaluated (their cached value is used)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ChannelError(422, "This is not a valid .xlsx file.")
    if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
        raise ChannelError(422, "The spreadsheet is too large when unpacked.")
    try:
        wb = _xml(z.read("xl/workbook.xml"))
        rels = {r.get("Id"): r.get("Target") for r in _xml(z.read("xl/_rels/workbook.xml.rels")).findall("p:Relationship", _NS)}
        first = wb.findall("m:sheets/m:sheet", _NS)[sheet_no]
        target = rels[first.get("{%s}id" % _NS["r"])]
        path = target.lstrip("/") if target.startswith("/") else "xl/" + target
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in _xml(z.read("xl/sharedStrings.xml")).findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter("{%s}t" % _NS["m"])))
        date_xf: set[int] = set()
        if "xl/styles.xml" in z.namelist():
            st = _xml(z.read("xl/styles.xml"))
            custom = {int(n.get("numFmtId")): n.get("formatCode") for n in st.findall("m:numFmts/m:numFmt", _NS)}
            for i, xf in enumerate(st.findall("m:cellXfs/m:xf", _NS)):
                fid = int(xf.get("numFmtId", "0"))
                if fid in _BUILTIN_DATE_FMTS or (fid in custom and _is_date_format(custom[fid])):
                    date_xf.add(i)
        sheet = _xml(z.read(path))
    except (KeyError, ValueError, AttributeError, SyntaxError, IndexError) as e:      # SyntaxError: lxml XMLSyntaxError (also refused entities)
        raise ChannelError(422, f"Could not read the spreadsheet: {type(e).__name__}.")
    rows: list[list[str]] = []
    for row in sheet.iter("{%s}row" % _NS["m"]):
        if len(rows) >= MAX_ROWS + 1:
            raise ChannelError(422, f"More than {MAX_ROWS} rows: split the file.")
        cells: dict[int, str] = {}
        for c in row.findall("m:c", _NS):
            ref = c.get("r") or ""
            letters = re.match(r"[A-Z]+", ref)
            if not letters:
                continue
            idx = 0
            for ch in letters.group(0):
                idx = idx * 26 + ord(ch) - 64
            t, v = c.get("t"), c.find("m:v", _NS)
            if t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter("{%s}t" % _NS["m"]))
            elif v is None or v.text is None:
                continue
            elif t == "s":
                val = shared[int(v.text)]
            elif t == "b":
                val = "TRUE" if v.text == "1" else "FALSE"
            elif t in ("str", "e"):
                val = v.text
            else:
                val = v.text
                if int(c.get("s", "0") or 0) in date_xf:
                    try:
                        val = _serial_to_text(float(v.text), True)
                    except ValueError:
                        pass
                else:                                     # 12.0 -> 12 ; keep decimals as typed
                    try:
                        d = Decimal(v.text)
                        val = format(d.normalize(), "f") if d == d.to_integral() else v.text
                    except Exception:
                        pass
            cells[idx - 1] = val
        if cells:
            rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
    return rows


# ── reading an upload ────────────────────────────────────────────────────────

def sniff(name: str, data: bytes) -> str:
    n = (name or "").lower()
    if data[:2] == b"PK" or n.endswith((".xlsx", ".xlsm")):
        return "xlsx"
    if n.endswith(".json") or data.lstrip()[:1] in (b"{", b"["):
        return "json"
    return "csv"


def rows_from_table(table: list[list[str]]) -> tuple[list[str], list[dict]]:
    if not table:
        raise ChannelError(422, "The file is empty.")
    headers = [str(h or "").strip() for h in table[0]]
    if not any(headers):
        raise ChannelError(422, "The first row must hold the column names.")
    out = []
    for r in table[1:]:
        if not any(str(c).strip() for c in r):
            continue
        out.append({h: (r[i] if i < len(r) else "") for i, h in enumerate(headers) if h})
    return [h for h in headers if h], out


def parse_file(name: str, data: bytes) -> tuple[list[str], list[dict]]:
    if len(data) > MAX_FILE_BYTES:
        raise ChannelError(413, "The file is larger than 10 MB: split it.")
    kind = sniff(name, data)
    if kind == "xlsx":
        return rows_from_table(read_xlsx(data))
    if kind == "json":
        try:
            body = json.loads(data.decode("utf-8-sig"))
        except ValueError as e:
            raise ChannelError(422, f"Invalid JSON: {e}")
        rows = body.get("rows", body) if isinstance(body, dict) else body
        if not isinstance(rows, list):
            raise ChannelError(422, 'JSON must be a list of objects or {"rows": [...]}.')
        rows = [r for r in rows if isinstance(r, dict)]
        return sorted({k for r in rows for k in r}), rows
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    sample = text[:2000]
    delim = ";" if sample.count(";") > sample.count(",") else ("\t" if sample.count("\t") > sample.count(",") else ",")
    table = list(csv.reader(io.StringIO(text), delimiter=delim))
    if len(table) > MAX_ROWS + 1:
        raise ChannelError(422, f"More than {MAX_ROWS} rows: split the file.")
    return rows_from_table(table)


def header_report(sync_mapping: list[dict], headers: list[str]) -> dict:
    """What the file lacks / has too much compared with the sync's mapping (before any row is read)."""
    have = {h.lower(): h for h in headers}
    wanted = [m for m in sync_mapping if m.get("source")]
    missing = [m["source"] for m in wanted if m["source"].lower() not in have
               and not any(str(x).startswith(("default:", "concat:")) for x in m.get("transforms", []))]
    used = {m["source"].lower() for m in wanted}
    return {"missing_columns": missing, "unused_columns": [h for h in headers if h.lower() not in used]}


def rename_to_sources(rows: list[dict], sync_mapping: list[dict]) -> list[dict]:
    """Match headers case-insensitively and ignoring surrounding spaces, so 'SKU ' and 'sku' both hit the mapped source 'sku'."""
    want = {m["source"].lower(): m["source"] for m in sync_mapping if m.get("source")}
    return [{want.get(k.strip().lower(), k): v for k, v in r.items()} for r in rows]


# ── templates and exports ────────────────────────────────────────────────────

def template_bytes(target: str, spec: dict, fmt: str) -> tuple[bytes, str, str]:
    cols = list(spec["fields"])
    mode = spec.get("mode", "write")
    if fmt == "csv":
        return write_csv(cols, []), "text/csv", f"{target}_template.csv"
    guide = [[c, spec["fields"][c], "yes" if c in spec.get("required", []) else "", spec.get("why", "") if i == 0 else ""]
             for i, c in enumerate(cols)]
    note = {"read_only": "Read-only: export only, this file cannot be imported.",
            "propose": "Rows become proposals; a second person approves them in the ERP.",
            "write": "Rows are written to the ERP (a dry run shows the changes first)."}[mode if mode in ("read_only", "propose") else "write"]
    data = write_xlsx([(target[:31], cols, []), ("Guide", ["field", "type", "required", "note"], [[note, "", "", ""], *guide])])
    return data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"{target}_template.xlsx"


def table_bytes(name: str, headers: list[str], rows: list[list[Any]], fmt: str) -> tuple[bytes, str, str]:
    if fmt == "csv":
        return write_csv(headers, rows), "text/csv", f"{name}.csv"
    return (write_xlsx([(name[:31], headers, rows)]),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"{name}.xlsx")


def mapped_table(sync, rows: list[tuple]) -> tuple[list[str], list[list[Any]]]:
    """ERP rows through an OUT sync's mapping (the same field -> column mapping, transforms included)."""
    from app.services.data_sync_service import transform
    cols = [m for m in sync.mapping if m.get("source")]
    return [m["source"] for m in cols], [[plain(transform(r.get(m["target"]), m.get("transforms", []), {})) for m in cols] for _u, r in rows]


def target_table(spec: dict, rows: list[tuple]) -> tuple[list[str], list[list[Any]]]:
    cols = list(spec["fields"])
    return cols, [[plain(r.get(c)) for c in cols] for _u, r in rows]


# ── Google Sheets ────────────────────────────────────────────────────────────

SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
_TOKEN_CACHE: dict[str, tuple[str, float]] = {}


class SheetsClient:
    """Sheets API v4 values read/write with a service account. config: spreadsheet_id, client_email, token_uri, api_base (all but
    the first two have defaults); secret: the service account's private key (PEM) or the whole key JSON."""

    def __init__(self, config: dict, private_key: str):
        self.cfg = config
        self.base = (config.get("api_base") or "https://sheets.googleapis.com").rstrip("/")
        self.token_uri = config.get("token_uri") or "https://oauth2.googleapis.com/token"
        self.email = config.get("client_email") or ""
        key = (private_key or "").strip()
        if key.startswith("{"):
            try:
                j = json.loads(key)
                key, self.email = j["private_key"], self.email or j["client_email"]
            except (ValueError, KeyError):
                raise ChannelError(422, "The service-account JSON must hold private_key and client_email.")
        self.key = key
        self.sid = config.get("spreadsheet_id") or ""
        if not (self.sid and self.email and self.key):
            raise ChannelError(422, "Google Sheets needs a spreadsheet id, the service-account e-mail and its private key.")

    async def _token(self) -> str:
        cached = _TOKEN_CACHE.get(self.email + self.token_uri)
        if cached and cached[1] > time.time() + 60:
            return cached[0]
        import jwt
        from app.core.provider_http import provider_client
        now = int(time.time())
        try:
            assertion = jwt.encode({"iss": self.email, "scope": SHEETS_SCOPE, "aud": self.token_uri, "iat": now, "exp": now + 3600},
                                   self.key, algorithm="RS256")
        except Exception as e:
            raise ChannelError(422, f"The service-account private key could not be used ({type(e).__name__}).")
        async with provider_client() as c:
            r = await c.post(self.token_uri, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
        if r.status_code != 200 or "access_token" not in r.json():
            raise ChannelError(502, f"Google refused the service account (HTTP {r.status_code}).")
        tok = r.json()
        _TOKEN_CACHE[self.email + self.token_uri] = (tok["access_token"], time.time() + int(tok.get("expires_in", 3600)))
        return tok["access_token"]

    async def _call(self, method: str, path: str, **kw):
        from app.core.provider_http import provider_client
        for attempt in range(3):
            token = await self._token()
            async with provider_client() as c:
                r = await c.request(method, f"{self.base}/v4/spreadsheets/{quote(self.sid)}{path}",
                                    headers={"Authorization": f"Bearer {token}"}, **kw)
            if r.status_code == 401:
                _TOKEN_CACHE.pop(self.email + self.token_uri, None)
                continue
            if r.status_code in (429, 500, 502, 503):
                await asyncio.sleep(min(float(r.headers.get("Retry-After", 0) or 0), 5) or 0.2 * (attempt + 1))
                continue
            if r.status_code == 403:
                raise ChannelError(403, "Google refused access: share the spreadsheet with the service-account e-mail (Editor).")
            if r.status_code == 404:
                raise ChannelError(404, "Spreadsheet or sheet/range not found.")
            if r.status_code >= 300:
                raise ChannelError(502, f"Google Sheets error HTTP {r.status_code}.")
            return r.json()
        raise ChannelError(502, "Google Sheets did not answer after 3 attempts.")

    async def read(self, rng: str) -> list[list[str]]:
        data = await self._call("GET", f"/values/{quote(rng, safe='')}", params={"majorDimension": "ROWS"})
        return [[str(c) for c in row] for row in data.get("values", [])]

    async def write(self, rng: str, table: list[list[Any]]) -> int:
        await self._call("POST", f"/values/{quote(rng, safe='')}:clear", json={})
        vals = [[("'" + c if isinstance(c, str) and c.startswith(FORMULA_START) else (_num_text(c) if isinstance(c, Decimal) else c))
                 for c in row] for row in table]
        res = await self._call("PUT", f"/values/{quote(rng, safe='')}", params={"valueInputOption": "RAW"},
                               json={"range": rng, "majorDimension": "ROWS", "values": vals})
        return int(res.get("updatedRows", len(table)))

    async def ping(self) -> str:
        meta = await self._call("GET", "", params={"fields": "properties.title"})
        return (meta.get("properties") or {}).get("title", "")


# ── SFTP ─────────────────────────────────────────────────────────────────────

class Remote:
    """What the SFTP connector needs from a transport (blocking calls; the connector runs them in a thread)."""
    def listdir(self, d: str) -> list[tuple[str, int]]: ...        # [(name, mtime)]
    def read(self, path: str) -> bytes: ...
    def write(self, path: str, data: bytes) -> None: ...
    def rename(self, a: str, b: str) -> None: ...
    def mkdir(self, d: str) -> None: ...
    def close(self) -> None: ...


CONNECT_TIMEOUT, IO_TIMEOUT = 15, 60


class ParamikoRemote(Remote):
    def __init__(self, cfg: dict, secret: dict):
        try:
            import paramiko
        except ImportError:
            raise ChannelError(501, "The SFTP library (paramiko) is not installed on this server. Ask the administrator to install it "
                                    "(pip install paramiko) before enabling SFTP channels.")
        pin = (cfg.get("host_key_sha256") or "").strip()
        if not pin:
            raise ChannelError(422, "Pin the server's host-key fingerprint (SHA256) in the channel settings; the connection is refused without it.")
        host, port = cfg["host"], int(cfg.get("port") or 22)
        check_remote_host(host)
        import base64
        import hashlib
        import socket
        try:
            sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT)         # connect timeout; the socket then keeps the I/O timeout
        except socket.timeout:
            raise ChannelError(504, f"TIMEOUT: {host}:{port} did not answer within {CONNECT_TIMEOUT} seconds.", "TIMEOUT")
        except OSError as e:
            raise ChannelError(502, f"CONNECT_FAILED: cannot reach {host}:{port} ({type(e).__name__}).", "CONNECT_FAILED")
        sock.settimeout(IO_TIMEOUT)
        tr = paramiko.Transport(sock)
        tr.banner_timeout = tr.auth_timeout = CONNECT_TIMEOUT
        try:
            tr.start_client(timeout=CONNECT_TIMEOUT)
            seen = "SHA256:" + base64.b64encode(hashlib.sha256(tr.get_remote_server_key().asbytes()).digest()).decode().rstrip("=")
            if seen != pin and seen.replace("SHA256:", "") != pin.replace("SHA256:", ""):                 # pinned before any credential is sent
                raise ChannelError(403, "HOST_KEY_MISMATCH: the server's host key does not match the pinned fingerprint. Connection refused.", "HOST_KEY_MISMATCH")
            if secret.get("private_key"):
                key = None
                for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
                    try:
                        key = cls.from_private_key(io.StringIO(secret["private_key"]), password=secret.get("passphrase") or None)
                        break
                    except Exception:
                        continue
                if key is None:
                    raise ChannelError(422, "The SSH private key could not be read.")
                tr.auth_publickey(cfg["username"], key)
            else:
                tr.auth_password(cfg["username"], secret.get("password") or "")
            self.sftp = paramiko.SFTPClient.from_transport(tr)
            self.sftp.get_channel().settimeout(IO_TIMEOUT)
        except ChannelError:
            tr.close()
            raise
        except paramiko.AuthenticationException:
            tr.close()
            raise ChannelError(401, "AUTH_FAILED: the server refused the user name or credentials.", "AUTH_FAILED")
        except (socket.timeout, TimeoutError):
            tr.close()
            raise ChannelError(504, "TIMEOUT: the server stopped answering.", "TIMEOUT")
        except Exception as e:
            tr.close()
            raise ChannelError(502, f"CONNECT_FAILED: SFTP connection failed ({type(e).__name__}).", "CONNECT_FAILED")
        self.tr = tr

    def listdir(self, d):
        import stat
        return [(a.filename, int(a.st_mtime or 0)) for a in self.sftp.listdir_attr(d) if not stat.S_ISDIR(a.st_mode or 0)]

    def read(self, path):
        with self.sftp.open(path, "rb") as f:
            return f.read(MAX_FILE_BYTES + 1)

    def write(self, path, data):
        with self.sftp.open(path, "wb") as f:
            f.write(data)

    def rename(self, a, b):
        try:
            self.sftp.posix_rename(a, b)             # replaces an existing file in one step (OpenSSH); plain SFTP rename refuses
        except (IOError, OSError, AttributeError):
            try:
                self.sftp.rename(a, b)
            except (IOError, OSError):
                self.sftp.remove(b)
                self.sftp.rename(a, b)

    def mkdir(self, d):
        try:
            self.sftp.mkdir(d)
        except OSError:
            pass

    def close(self):
        try:
            self.sftp.close()
        finally:
            self.tr.close()


REMOTE_FACTORY = ParamikoRemote            # tests install an in-memory Remote here


def check_remote_host(host: str) -> None:
    """Same egress policy as every other outbound connection (local simulators only outside production; public hosts only in live)."""
    from app.core.provider_http import EgressBlocked, _is_local_host, _refuse_internal, egress_mode
    mode = egress_mode()
    if mode == "off":
        raise EgressBlocked("Provider traffic is switched off (PROVIDER_EGRESS=off).")
    if mode == "local" and not _is_local_host(host):
        raise EgressBlocked(f"Only local servers are allowed here; refused {host}.")
    if mode == "live":
        _refuse_internal(host)


class SftpChannel:
    def __init__(self, cfg: dict, secret: dict):
        self.cfg, self.secret = cfg, secret
        self.dir = (cfg.get("remote_dir") or "/").rstrip("/") or "/"

    def _join(self, *p: str) -> str:
        return "/".join([self.dir.rstrip("/"), *p]) if self.dir != "/" else "/" + "/".join(p)

    def _open(self) -> Remote:
        return REMOTE_FACTORY(self.cfg, self.secret)

    async def _run(self, fn):
        def go():
            r = self._open()
            try:
                return fn(r)
            finally:
                r.close()
        return await asyncio.to_thread(go)

    async def ping(self) -> str:
        n = await self._run(lambda r: len(r.listdir(self.dir)))
        return f"{n} entries in {self.dir}"

    async def fetch(self, pattern: str, limit: int = 20) -> list[tuple[str, bytes]]:
        pats = [p.strip() for p in (pattern or "*.csv,*.xlsx,*.json").split(",") if p.strip()]

        def go(r: Remote):
            names = sorted((m, n) for n, m in r.listdir(self.dir) if any(fnmatch.fnmatch(n, p) for p in pats) and not n.endswith(".part"))
            out = []
            for _m, n in names[:limit]:
                data = r.read(self._join(n))
                if len(data) > MAX_FILE_BYTES:
                    raise ChannelError(413, f"{n} is larger than 10 MB.")
                out.append((n, data))
            return out
        return await self._run(go)

    async def finish(self, name: str, ok: bool) -> None:
        sub = "processed" if ok else "failed"

        def go(r: Remote):
            r.mkdir(self._join(sub))
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            r.rename(self._join(name), self._join(sub, f"{stamp}-{name}"))
        await self._run(go)

    async def put(self, name: str, data: bytes) -> str:
        def go(r: Remote):
            tmp = self._join(name + ".part")
            r.write(tmp, data)
            r.rename(tmp, self._join(name))                       # the receiver never sees a half-written file
        await self._run(go)
        return self._join(name)


# ── channel records ──────────────────────────────────────────────────────────

CONFIG_KEYS = {"SHEETS": {"spreadsheet_id", "client_email", "token_uri", "api_base"},
               "SFTP": {"host", "port", "username", "remote_dir", "host_key_sha256"}}


def clean_config(kind: str, cfg: dict) -> dict:
    if kind not in CONFIG_KEYS:
        raise ChannelError(422, "Channel kind must be SHEETS or SFTP.")
    out = {k: v for k, v in (cfg or {}).items() if k in CONFIG_KEYS[kind] and v not in (None, "")}
    if kind == "SHEETS" and not (out.get("spreadsheet_id") and out.get("client_email")):
        raise ChannelError(422, "Google Sheets needs spreadsheet_id and client_email (the service account).")
    if kind == "SFTP":
        if not (out.get("host") and out.get("username")):
            raise ChannelError(422, "SFTP needs a host and a user name.")
        if not re.fullmatch(r"[A-Za-z0-9.\-]+|\[[0-9a-fA-F:]+\]", str(out["host"])):
            raise ChannelError(422, "The SFTP host is not a valid name or address.")
        out["port"] = int(out.get("port") or 22)
    for k in ("token_uri", "api_base"):
        if out.get(k) and not str(out[k]).startswith(("https://", "http://")):
            raise ChannelError(422, f"{k} must be an http(s) URL.")
    return out


def secret_json(kind: str, secret: Optional[dict]) -> Optional[str]:
    from app.services.data_sync_service import encrypt
    if not secret:
        return None
    allowed = {"SHEETS": {"private_key"}, "SFTP": {"password", "private_key", "passphrase"}}[kind]
    return encrypt(json.dumps({k: v for k, v in secret.items() if k in allowed and v}))


def open_channel(ch):
    from app.services.data_sync_service import decrypt
    sec = json.loads(decrypt(ch.secret)) if ch.secret else {}
    if ch.kind == "SHEETS":
        return SheetsClient(ch.config, sec.get("private_key", ""))
    return SftpChannel(ch.config, sec)


def out_view(ch) -> dict:
    return {"id": str(ch.id), "name": ch.name, "kind": ch.kind, "config": ch.config, "active": ch.active, "has_secret": bool(ch.secret),
            "last_test_at": ch.last_test_at.isoformat() if ch.last_test_at else None, "last_test_ok": ch.last_test_ok,
            "last_test_detail": ch.last_test_detail}


# ── running a bound sync ─────────────────────────────────────────────────────

async def channel_of(db, sync, opts: dict):
    from app.models.m60_channels import SyncChannel
    cid = opts.get("channel_id")
    if not cid:
        raise ChannelError(422, "This sync is not bound to a channel.")
    ch = await db.get(SyncChannel, uuid.UUID(str(cid)))
    if ch is None or not ch.active:
        raise ChannelError(409, "The channel is missing or switched off.")
    return ch


async def run_bound(db, sync, *, dry_run: bool, user: str, actor=None, trigger: str = "MANUAL"):
    """Run a channel-bound sync: IN reads the sheet/files and runs the normal inbound engine (validation, dry run, proposals,
    rollback all unchanged); OUT writes the mapped ERP rows to the sheet / a dated file and advances the watermark."""
    from app.models.data_sync import SyncRun
    from app.services import data_sync_service as dss
    from app.services import m50_sync as m50
    opts = await m50.options(db, sync)
    ch = await channel_of(db, sync, opts)
    client = open_channel(ch)
    fmt = opts.get("format") or "csv"
    path = opts.get("path") or ("Sheet1" if ch.kind == "SHEETS" else "*.csv,*.xlsx")
    if sync.direction == "IN":
        runs = []
        if ch.kind == "SHEETS":
            headers, rows = rows_from_table(await client.read(path))
            rows = rename_to_sources(rows, sync.mapping)
            rep = header_report(sync.mapping, headers)
            if rep["missing_columns"]:
                raise ChannelError(422, f"The sheet lacks the column(s): {', '.join(rep['missing_columns'])}.")
            r = await dss.run_in(db, sync, rows, dry_run=dry_run, user=user, trigger=trigger, full_snapshot=bool(opts.get("full_snapshot", True)),
                                 actor=actor)
            return [r]
        files = await client.fetch(path)
        for name, data in files:
            ok = False
            try:
                headers, rows = parse_file(name, data)
                rep = header_report(sync.mapping, headers)
                if rep["missing_columns"]:
                    raise ChannelError(422, f"{name}: missing column(s) {', '.join(rep['missing_columns'])}.")
                r = await dss.run_in(db, sync, rename_to_sources(rows, sync.mapping), dry_run=dry_run, user=user, trigger=trigger,
                                     full_snapshot=bool(opts.get("full_snapshot", False)), actor=actor)
                runs.append(r)
                ok = (r.counts.get("error", 0) == 0)
            except ChannelError as e:
                runs.append(SyncRun(sync_id=sync.id, version=sync.version, dry_run=dry_run, trigger=trigger, run_by=user, status="FAILED",
                                    counts={}, diff=[], before=[], attempts=1, errors=[{"error": str(e)}],
                                    started_at=datetime.now(timezone.utc), finished_at=datetime.now(timezone.utc)))
                db.add(runs[-1])
            if not dry_run:
                await client.finish(name, ok)
        return runs
    # OUT
    since = m50.Cursor(sync.watermark, sync.watermark_id) if sync.watermark else None     # G3 composite cursor (legacy: id None)
    rows = await m50.export_rows(db, await m50.spec_for(db, sync.target, opts), since, opts, actor, limit=20000)
    headers, table = mapped_table(sync, rows)
    run = SyncRun(sync_id=sync.id, version=sync.version, dry_run=dry_run, trigger=trigger, run_by=user,
                  counts={"sent": 0 if dry_run else len(table)}, diff=[dict(zip(headers, r)) for r in table[:200]],
                  input=[dict(zip(headers, r)) for r in table[:dss.MAX_INPUT_KEEP]])
    db.add(run)
    if table and not dry_run:
        try:
            if ch.kind == "SHEETS":
                await client.write(path, [headers, *table])
            else:
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
                data, _ct, _n = table_bytes(f"{sync.target}_{stamp}", headers, table, "xlsx" if fmt == "xlsx" else "csv")
                await client.put(f"{sync.target}_{stamp}.{'xlsx' if fmt == 'xlsx' else 'csv'}", data)
        except ChannelError as e:
            run.status, run.errors, run.finished_at = "FAILED", [{"error": str(e)}], datetime.now(timezone.utc)
            await db.flush()
            return [run]
        if rows[-1][0] is not None:
            sync.watermark, sync.watermark_id = rows[-1][0]
    run.status, run.finished_at = "SUCCESS", datetime.now(timezone.utc)
    await db.flush()
    return [run]


# ── schedule ─────────────────────────────────────────────────────────────────

async def tick(db) -> int:
    """Run due channel-bound syncs (every_minutes). Claim first (SKIP LOCKED, next_run_at moved and committed), run after. The run is
    made as the sync's creator and refused if that person is no longer active or no longer holds the target's right."""
    from fastapi import HTTPException
    from sqlalchemy import cast, select
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.orm import selectinload

    from app.models.data_sync import SyncDefinition, SyncRun
    from app.models.m50_data_sso import SyncOptions
    from app.models.role import Role
    from app.models.user import User
    due = (await db.execute(
        select(SyncDefinition).join(SyncOptions, SyncOptions.sync_id == SyncDefinition.id)
        .where(SyncDefinition.active.is_(True), SyncDefinition.every_minutes.is_not(None), SyncDefinition.source_kind == "UPLOAD",
               cast(SyncOptions.options, JSONB)["channel_id"].astext.is_not(None),
               (SyncDefinition.next_run_at.is_(None)) | (SyncDefinition.next_run_at <= datetime.now(timezone.utc)))
        .order_by(SyncDefinition.next_run_at.asc().nullsfirst()).limit(5).with_for_update(skip_locked=True, of=SyncDefinition))).scalars().all()
    for s in due:
        s.next_run_at = datetime.now(timezone.utc) + timedelta(minutes=s.every_minutes)
    await db.commit()
    n = 0
    for s in due:
        sid, sver = s.id, s.version              # a rollback below expires the instance
        try:
            owner = (await db.execute(select(User).where(User.username == s.created_by)
                                      .options(selectinload(User.roles).selectinload(Role.permissions),
                                               selectinload(User.roles).selectinload(Role.access_scopes),
                                               selectinload(User.access_scopes)))).scalars().first()
            if owner is None or not owner.is_active:
                raise ChannelError(403, "The person who created this sync is no longer active.")
            from app.api.v1.endpoints.data_sync import _may_run
            try:
                _may_run(owner, s)
            except HTTPException as e:
                raise ChannelError(403, f"The sync's creator may no longer run it: {e.detail}")
            await run_bound(db, s, dry_run=False, user="scheduler", actor=owner, trigger="SCHEDULED")
        except Exception as e:                                                    # recorded, never stops the others
            await db.rollback()
            db.add(SyncRun(sync_id=sid, version=sver, trigger="SCHEDULED", status="FAILED", errors=[{"error": str(e)[:300]}],
                           run_by="scheduler", finished_at=datetime.now(timezone.utc)))
        await db.commit()
        n += 1
    return n
