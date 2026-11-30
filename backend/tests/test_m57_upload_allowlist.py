"""M57.S01.T017: one upload allowlist (extension + MIME + magic bytes) for every upload path (no DB needed).

Before: core/file_validator.validate_upload checked magic bytes only when it recognised them, so a declared image/png or
application/pdf with arbitrary bytes passed, and the extension was never compared. Now both validate_upload and the document
storage use app/core/file_types.py, which S03.T007 reuses for engineering files.
"""
import asyncio
import io
import struct

import pytest
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

from app.core import file_types as ft
from app.core.file_validator import ALLOWED_DOC_TYPES, validate_upload

PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _up(name, mime, data):
    return UploadFile(io.BytesIO(data), filename=name, headers=Headers({"content-type": mime}))


def _validate(name, mime, data, allowed=ALLOWED_DOC_TYPES):
    return asyncio.run(validate_upload(_up(name, mime, data), allowed_types=allowed))


def test_validate_upload_accepts_matching_files():
    assert _validate("POVU_coa.pdf", "application/pdf", PDF) == PDF
    assert _validate("label.png", "image/png", PNG) == PNG
    assert _validate("prices.csv", "text/csv", "code,price\nPOVU-SLES,182.5\n".encode())


@pytest.mark.parametrize("name,mime,data", [
    ("coa.pdf", "application/pdf", b"MZ\x90\x00 not a pdf"),          # declared PDF, unknown bytes: passed before
    ("label.png", "image/png", b"<html><script>x</script>"),          # declared PNG, HTML bytes: passed before
    ("coa.exe", "application/pdf", PDF),                              # extension outside the allowlist
    ("coa.png", "application/pdf", PDF),                              # extension and declared type disagree
    ("photo.webp", "image/webp", b"RIFF\x00\x00\x00\x00AVI LIST"),    # RIFF but not WEBP
    ("prices.csv", "text/csv", b"a,b\x00\x01"),                       # binary in a text file
])
def test_validate_upload_refuses_mismatches(name, mime, data):
    with pytest.raises(HTTPException) as e:
        _validate(name, mime, data)
    assert e.value.status_code == 415


def _glb():
    body = b'{"asset":{"version":"2.0"}}  '
    chunk = struct.pack("<II", len(body), 0x4E4F534A) + body
    return b"glTF" + struct.pack("<II", 2, 12 + len(chunk)) + chunk


def _stl_binary(n=2):
    return b"POVU bottle".ljust(80, b" ") + struct.pack("<I", n) + b"\x00" * (50 * n)


@pytest.mark.parametrize("name,data", [
    ("bottle.step", b"ISO-10303-21;\nHEADER;\nENDSEC;\nEND-ISO-10303-21;\n"),
    ("bottle.stl", _stl_binary()),
    ("bottle.stl", b"solid povu\nfacet normal 0 0 1\nouter loop\nendloop\nendfacet\nendsolid povu\n"),
    ("bottle.glb", _glb()),
    ("cap.obj", b"# POVU cap\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"),
    ("carton.dxf", b"  0\nSECTION\n  2\nHEADER\n  0\nENDSEC\n  0\nEOF\n"),
    ("label.svg", b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10"/></svg>'),
])
def test_engineering_files_are_recognised(name, data):
    ext, mime = ft.mime_for(name)
    assert ft.check_upload(name, mime, data, ft.ENGINEERING) == mime


@pytest.mark.parametrize("name,data", [
    ("bottle.stl", _stl_binary()[:-10]),                                       # triangle count does not match the size
    ("bottle.glb", _glb()[:-1]),                                               # declared length does not match
    ("bottle.step", b"PK\x03\x04 zip pretending to be STEP"),
    ("label.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'),
    ("label.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><rect onload="x()"/></svg>'),
    ("label.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><image href="https://example.com/a.png"/></svg>'),
    ("label.svg", b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg>&x;</svg>'),
    ("cap.obj", b"MZ\x90\x00"),
])
def test_engineering_files_with_wrong_or_active_content_are_refused(name, data):
    with pytest.raises(ft.FileTypeError):
        ft.check_upload(name, ft.MIME[ft.mime_for(name)[0]], data, ft.ENGINEERING)


def test_document_storage_uses_the_same_table(tmp_path):
    from app.services.document_storage_service import ALLOWED_MIME_TYPES, LocalDocumentStorage
    assert all(ft.MIME[e] == m for e, m in ALLOWED_MIME_TYPES.items())
    store = LocalDocumentStorage(tmp_path)
    ok = asyncio.run(store.store_upload(_up("coa.pdf", "application/pdf", PDF)))
    assert ok.mime_type == "application/pdf"
    for name, mime, data in (("coa.pdf", "application/pdf", b"MZ"), ("coa.stl", "model/stl", _stl_binary())):
        with pytest.raises(HTTPException) as e:
            asyncio.run(store.store_upload(_up(name, mime, data)))
        assert e.value.status_code == 415
