"""M52 G16: the e-signature snapshot PDF keeps Turkish and other accented text readable. Letters the built-in font lacks become
their base letter instead of "?", letters it has are kept, and the PDF stays well-formed and deterministic."""
from app.services.esign_provider_service import _pdf, _pdf_text


def test_turkish_letters_keep_their_base_letter_and_shared_letters_are_kept():
    assert _pdf_text("Şişli Iğdır ığdır İstanbul ÇÖÜ çöü") == "Sisli Igdir igdir Istanbul ÇÖÜ çöü"
    assert _pdf_text("POVU AllClean 1 L | 10 PCS | KES 3,360.00") == "POVU AllClean 1 L | 10 PCS | KES 3,360.00"
    assert _pdf_text("Zoë café €5 – ‘quote’") == "Zoë café €5 – ‘quote’"            # WinAnsi has these
    assert _pdf_text("ţară ńoño") == "tara noño"                                      # decomposed to the base letter where possible
    assert _pdf_text("数量 10") == "?? 10"                                             # nothing to fall back to


def test_pdf_is_well_formed_deterministic_and_declares_the_encoding():
    lines = ["Teklif: POVU bulaşık deterjanı 750 ml", "Müşteri: Şişli Market (sentetik)", "Signature: /sig1/"]
    a, b = _pdf(lines), _pdf(lines)
    assert a == b and a.startswith(b"%PDF-1.4") and a.rstrip().endswith(b"%%EOF")
    assert b"/Encoding /WinAnsiEncoding" in a
    assert "POVU bulasik deterjani 750 ml".encode("cp1252") in a and "Müsteri: Sisli Market".encode("cp1252") in a and b"?" not in a
    stream = a.split(b"stream\n", 1)[1].split(b"\nendstream", 1)[0]
    declared = int(a.split(b"/Length ", 1)[1].split(b" ", 1)[0])
    assert declared == len(stream)                                                    # the stream length matches its bytes
    xref_at = int(a.rsplit(b"startxref\n", 1)[1].split(b"\n", 1)[0])
    assert a[xref_at:xref_at + 4] == b"xref"


def test_brackets_and_backslashes_are_escaped():
    out = _pdf(["a (b) c \\ d"])
    assert b"(a \\(b\\) c \\\\ d) '" in out
