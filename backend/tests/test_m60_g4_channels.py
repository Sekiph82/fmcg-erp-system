"""M60.G4 channels (no DB): xlsx/csv files, Google Sheets against a local mock of API v4, SFTP connector logic against an
in-memory remote. The DB-backed run through the API is in test_m60_g4_channels_db.py."""
import asyncio
import io
import json
import zipfile
from datetime import datetime
from decimal import Decimal

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core import provider_http
from app.services import data_sync_service as dss
from app.services import m60_sync_channels as ch
from tests.provider_sim import sheets_app as sim

PEM_PRIV = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PRIV = PEM_PRIV.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
PUB = PEM_PRIV.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
EMAIL = "povu-sync@povu-demo.iam.test"


# ── files ────────────────────────────────────────────────────────────────────

def test_xlsx_roundtrip_keeps_text_numbers_and_neutralises_formulas():
    data = ch.write_xlsx([("Machines", ["code", "name", "capacity", "note"],
                           [["MC-1", "Filler & <1>", Decimal("1200.50"), "=HYPERLINK(\"x\")"], ["MC-2", "Mixer", 3, "+cmd"]])])
    table = ch.read_xlsx(data)
    assert table[0] == ["code", "name", "capacity", "note"]
    assert table[1][:3] == ["MC-1", "Filler & <1>", "1200.5"] and table[1][3] == "'=HYPERLINK(\"x\")"
    assert table[2][2] == "3" and table[2][3] == "'+cmd"
    headers, rows = ch.parse_file("m.xlsx", data)
    assert headers == ["code", "name", "capacity", "note"] and rows[1]["name"] == "Mixer"


def test_csv_export_neutralises_formulas_and_excel_opens_utf8():
    b = ch.write_csv(["a", "b"], [["=1+1", "Kiswahili: habari"], [Decimal("-5"), "x"]])
    assert b.startswith("﻿".encode())
    _h, rows = ch.parse_file("x.csv", b)
    assert rows[0]["a"] == "'=1+1" and rows[1]["a"] == "-5" and rows[0]["b"] == "Kiswahili: habari"


def test_dates_typed_in_excel_become_iso_dates_and_semicolon_csv_is_read():
    # build a sheet whose cell is a serial number with a date style (numFmtId 14), as Excel stores a typed date
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="x"/></Relationships>')
        z.writestr("xl/styles.xml", '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>')
        z.writestr("xl/sharedStrings.xml", '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>due</t></si><si><t>qty</t></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                   '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
                   '<row r="2"><c r="A2" s="1"><v>46372</v></c><c r="B2"><v>12.0</v></c></row></sheetData></worksheet>')
    _h, rows = ch.parse_file("d.xlsx", buf.getvalue())
    assert rows == [{"due": "2026-12-16", "qty": "12"}]
    _h, rows = ch.parse_file("e.csv", b"code;name\nA;Povu\n")
    assert rows == [{"code": "A", "name": "Povu"}]


def test_bad_and_hostile_files_are_refused_cleanly():
    with pytest.raises(ch.ChannelError):
        ch.read_xlsx(b"PK not a zip")
    with pytest.raises(ch.ChannelError) as e:
        ch.parse_file("big.csv", b"a\n" * 6_000_000)
    assert e.value.status == 413
    xxe = (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
           b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets><sheet name="&e;" sheetId="1"/></sheets></workbook>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", xxe)
        z.writestr("xl/_rels/workbook.xml.rels", "<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'/>")
    with pytest.raises(ch.ChannelError):
        ch.read_xlsx(buf.getvalue())
    with pytest.raises(ch.ChannelError):
        ch.parse_file("e.csv", b"")


def test_header_report_and_case_insensitive_matching():
    mapping = [{"target": "sku", "source": "SKU", "transforms": []}, {"target": "name", "source": "Name", "transforms": []},
               {"target": "uom", "source": None, "transforms": ["default:PCS"]}]
    rep = ch.header_report(mapping, ["sku", "extra"])
    assert rep == {"missing_columns": ["Name"], "unused_columns": ["extra"]}
    assert ch.rename_to_sources([{" sku ": "A", "name": "N"}], mapping) == [{"SKU": "A", "Name": "N"}]


def test_templates_for_every_target_in_both_formats():
    for t, spec in dss.TARGETS.items():
        if spec.get("adapter"):
            continue
        csv_b, ct, name = ch.template_bytes(t, spec, "csv")
        assert name == f"{t}_template.csv" and csv_b.decode("utf-8-sig").strip().split(",")[0] == next(iter(spec["fields"]))
        x_b, _ct, name = ch.template_bytes(t, spec, "xlsx")
        assert ch.read_xlsx(x_b)[0] == list(spec["fields"]) and name.endswith(".xlsx")


# ── Google Sheets against the local mock ─────────────────────────────────────

@pytest.fixture
def sheets():
    sim.reset()
    ch._TOKEN_CACHE.clear()
    sim.register(EMAIL, PUB, {"sheet-ok", "nope"})
    sim.SHEETS["sheet-ok"] = {"Machines": [["machine_code", "machine_name"], ["MC-1", "Filler 1"]]}
    sim.SHEETS["sheet-other"] = {"Sheet1": []}
    provider_http.set_test_transport(httpx.ASGITransport(app=sim.app))
    yield sim
    provider_http.set_test_transport(None)


def _cfg(sid="sheet-ok"):
    return {"spreadsheet_id": sid, "client_email": EMAIL, "token_uri": "http://sheets.test/token", "api_base": "http://sheets.test"}


def test_sheets_read_write_ping_and_token_is_cached(sheets):
    c = ch.SheetsClient(_cfg(), PRIV)
    assert asyncio.run(c.ping()) == "POVU sheet sheet-ok"
    assert asyncio.run(c.read("Machines")) == [["machine_code", "machine_name"], ["MC-1", "Filler 1"]]
    n = asyncio.run(c.write("Machines", [["machine_code", "capacity", "note"], ["MC-2", Decimal("12.50"), "=bad"]]))
    assert n == 2
    assert sim.SHEETS["sheet-ok"]["Machines"] == [["machine_code", "capacity", "note"], ["MC-2", "12.5", "'=bad"]]
    assert [c_ for c_ in sim.CALLS if c_ == ("POST", "/token")] and sum(1 for c_ in sim.CALLS if c_[1] == "/token") == 1


def test_sheets_refusals_are_explained(sheets):
    with pytest.raises(ch.ChannelError) as e:
        asyncio.run(ch.SheetsClient(_cfg("sheet-other"), PRIV).ping())
    assert e.value.status == 403 and "share the spreadsheet" in str(e.value)
    with pytest.raises(ch.ChannelError) as e:
        asyncio.run(ch.SheetsClient(_cfg("nope"), PRIV).ping())
    assert e.value.status == 404
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    ch._TOKEN_CACHE.clear()
    with pytest.raises(ch.ChannelError) as e:
        asyncio.run(ch.SheetsClient(_cfg(), other).ping())
    assert e.value.status == 502 and "refused the service account" in str(e.value)
    with pytest.raises(ch.ChannelError):
        ch.SheetsClient({"spreadsheet_id": "x"}, "")
    with pytest.raises(ch.ChannelError) as e:
        ch.SheetsClient(_cfg(), "-----BEGIN PRIVATE KEY-----\nnot a key\n-----END PRIVATE KEY-----")
        asyncio.run(ch.SheetsClient(_cfg(), "-----BEGIN PRIVATE KEY-----\nnot a key\n-----END PRIVATE KEY-----").ping())
    assert e.value.status == 422


def test_sheets_retries_a_transient_error_and_accepts_the_key_json(sheets):
    sim.FAIL_NEXT.extend([503])
    key_json = json.dumps({"private_key": PRIV, "client_email": EMAIL})
    c = ch.SheetsClient({k: v for k, v in _cfg().items() if k != "client_email"}, key_json)
    assert asyncio.run(c.ping()).startswith("POVU sheet")


def test_egress_off_refuses_the_sheets_call(sheets, monkeypatch):
    monkeypatch.setattr(provider_http.settings, "PROVIDER_EGRESS", "off", raising=False)
    provider_http.set_test_transport(None)
    with pytest.raises(Exception) as e:
        asyncio.run(ch.SheetsClient(_cfg(), PRIV).ping())
    assert "off" in str(e.value).lower() or "blocked" in type(e.value).__name__.lower()


# ── SFTP connector logic ─────────────────────────────────────────────────────

class MemRemote(ch.Remote):
    FILES: dict[str, tuple[bytes, int]] = {}
    DIRS: set[str] = set()

    def __init__(self, cfg, secret):
        pass

    def listdir(self, d):
        d = d.rstrip("/") + "/"
        return [(p[len(d):], m) for p, (_b, m) in self.FILES.items() if p.startswith(d) and "/" not in p[len(d):]]

    def read(self, path):
        return self.FILES[path][0]

    def write(self, path, data):
        self.FILES[path] = (data, 9_999_999_999)

    def rename(self, a, b):
        self.FILES[b] = self.FILES.pop(a)

    def mkdir(self, d):
        self.DIRS.add(d)

    def close(self):
        pass


@pytest.fixture
def mem(monkeypatch):
    MemRemote.FILES, MemRemote.DIRS = {}, set()
    monkeypatch.setattr(ch, "REMOTE_FACTORY", MemRemote)
    return MemRemote


def test_sftp_fetches_oldest_first_by_pattern_and_moves_files(mem):
    mem.FILES.update({"/in/b.csv": (b"a\n1\n", 200), "/in/a.csv": (b"a\n2\n", 100), "/in/note.txt": (b"x", 50), "/in/c.xlsx.part": (b"x", 10)})
    s = ch.SftpChannel({"remote_dir": "/in"}, {})
    files = asyncio.run(s.fetch("*.csv,*.xlsx"))
    assert [n for n, _ in files] == ["a.csv", "b.csv"]
    asyncio.run(s.finish("a.csv", True))
    asyncio.run(s.finish("b.csv", False))
    names = set(mem.FILES)
    assert "/in/a.csv" not in names and any(n.startswith("/in/processed/") and n.endswith("-a.csv") for n in names)
    assert any(n.startswith("/in/failed/") and n.endswith("-b.csv") for n in names)
    assert {"/in/processed", "/in/failed"} <= mem.DIRS


def test_sftp_put_is_atomic_and_ping_counts(mem):
    s = ch.SftpChannel({"remote_dir": "/out/"}, {})
    path = asyncio.run(s.put("invoices_1.csv", b"x"))
    assert path == "/out/invoices_1.csv" and "/out/invoices_1.csv.part" not in mem.FILES and mem.FILES[path][0] == b"x"
    assert asyncio.run(s.ping()) == "1 entries in /out"


def test_sftp_needs_the_library_and_a_pinned_host_key():
    cfg = {"host": "sftp.povu-demo.test", "username": "u", "remote_dir": "/"}
    with pytest.raises(ch.ChannelError) as e:
        ch.ParamikoRemote(cfg, {"password": "x"})
    try:
        import paramiko  # noqa: F401
        assert e.value.status == 422 and "fingerprint" in str(e.value)
    except ImportError:
        assert e.value.status == 501 and "paramiko" in str(e.value)


def test_channel_config_is_whitelisted_and_validated():
    assert ch.clean_config("SFTP", {"host": "sftp.povu-demo.test", "username": "acc", "evil": 1, "port": "2222"}) == {
        "host": "sftp.povu-demo.test", "username": "acc", "port": 2222}
    for kind, cfg in (("SFTP", {"host": "a b", "username": "u"}), ("SFTP", {"username": "u"}), ("SHEETS", {"spreadsheet_id": "x"}), ("FTP", {})):
        with pytest.raises(ch.ChannelError):
            ch.clean_config(kind, cfg)
    with pytest.raises(ch.ChannelError):
        ch.clean_config("SHEETS", {"spreadsheet_id": "x", "client_email": "e", "api_base": "ftp://x"})


def test_secret_is_encrypted_and_only_allowed_keys_are_kept():
    enc = ch.secret_json("SFTP", {"password": "pw-secret", "private_key": "", "junk": "x"})
    assert "pw-secret" not in enc
    assert json.loads(dss.decrypt(enc)) == {"password": "pw-secret"}
    assert ch.secret_json("SHEETS", None) is None
