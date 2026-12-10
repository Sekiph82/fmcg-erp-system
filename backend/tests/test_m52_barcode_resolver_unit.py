"""M52 barcode audit: the one GS1 parser and the label symbols (no database).

Scanner output forms: human-readable "(01)…", raw with FNC1 sent as GS (0x1D), AIM prefixes (]C1 GS1-128, ]d2 DataMatrix,
]Q3 QR). Labels: GS1-128 must start with FNC1 and separate variable-length fields with FNC1; EAN-13 must carry a valid
check digit; SSCC must keep the whole company prefix. Synthetic POVU data only.
"""
import base64
from datetime import date
from decimal import Decimal

import barcode as bc
import pytest

from app.services import barcode_resolver as br
from app.services import gs1_service as gs1

GTIN = "06164000000010"          # synthetic POVU-style GTIN-14, valid check digit
EXP = date(2028, 12, 1)


def test_check_digits():
    assert br.valid_check_digit(GTIN) and br.valid_check_digit(GTIN[1:])
    assert not br.valid_check_digit("06164000000011")
    assert br.valid_check_digit("106141411234567897")          # GS1 specification SSCC example
    assert gs1.validate_gtin(GTIN) and not gs1.validate_gtin("06164000000011")


@pytest.mark.parametrize("scan", [
    f"(01){GTIN}(10)POVU-L2612(17)281201",
    f"\x1d01{GTIN}\x1d10POVU-L2612\x1d17281201",              # what build_gs1_ai_string records as the raw string
    f"]C101{GTIN}10POVU-L2612\x1d17281201",                    # keyboard-wedge GS1-128 with AIM id, FNC1 as GS
    f"]d201{GTIN}10POVU-L2612\x1d17281201",                    # GS1 DataMatrix
    f"01{GTIN}17281201" + "10POVU-L2612",                      # fixed fields first, variable last: no separator needed
    f"  (01){GTIN}(10)POVU-L2612(17)281201\r\n",
])
def test_parse_every_scanner_form(scan):
    assert br.parse_gs1(scan) == {"01": GTIN, "10": "POVU-L2612", "17": "281201"}
    assert gs1.parse_gs1_string(scan) == {"01": GTIN, "10": "POVU-L2612", "17": "281201"}


def test_lot_no_longer_swallows_the_following_ai():
    """Regression: GS used to be stripped before parsing, so (10) ran into (17): lot 'POVU-L261217281201'."""
    _, raw = gs1.build_gs1_ai_string(GTIN, "POVU-L2612", EXP)
    assert gs1.parse_gs1_string(raw)["10"] == "POVU-L2612"


def test_weights_counts_dates_and_rejections():
    ai = br.parse_gs1("(10)POVU-RM7(3103)012400")
    assert br.gs1_quantity(ai) == Decimal("12.4")                      # 12.4 kg bag
    assert br.gs1_quantity(br.parse_gs1(f"(02){GTIN}(37)24")) == 24
    assert br.gs1_date("281201") == EXP and br.gs1_date("281200") == date(2028, 12, 31) and br.gs1_date("281301") is None
    for not_gs1 in ("POVU-L2612", "6164000000010", "SKU-POVU-1", "(01)123", "(05)abc", "01" + GTIN[:10]):
        assert br.parse_gs1_strict(not_gs1) is None, not_gs1
    assert not br.looks_gs1("6164000000010") and br.looks_gs1(f"01{GTIN}") and br.looks_gs1("]C1x")
    assert br.parse_gs1("00106141411234567897") == {"00": "106141411234567897"}


def test_gtin_forms_match_ean13_upc_and_gtin14():
    assert br.gtin_forms(GTIN)[:2] == [GTIN, GTIN[1:]]
    assert set(br.gtin_forms("6164000000010")) >= {GTIN, "6164000000010"}


def test_gs1_128_symbol_has_fnc1_start_and_separator():
    hr, _ = gs1.build_gs1_ai_string(GTIN, "POVU-L2612", EXP)
    data = br.element_string(br.parse_gs1(hr), separator=br.FNC1)
    assert data == f"01{GTIN}10POVU-L2612{br.FNC1}17281201"
    words = bc.get_barcode_class("gs1_128")(data)._build() if not hasattr(bc.get_barcode_class("gs1_128")(data), "encoded") \
        else bc.get_barcode_class("gs1_128")(data).encoded
    assert words[0] == 105 and words[1] == 102                 # START C, FNC1 → scanners report ]C1
    assert words.count(102) == 2                                # FNC1 after the variable-length lot
    svg = base64.b64decode(gs1._generate_barcode_b64(hr, "GS1_128")).decode()
    assert svg.lstrip().startswith("<?xml") and "<rect" in svg


def test_ean13_needs_a_valid_gtin_and_bad_values_get_no_symbol():
    assert gs1._generate_barcode_b64(GTIN, "EAN13")             # 14-digit with leading 0 → its GTIN-13
    assert gs1._generate_barcode_b64("06164000000011", "EAN13") is None
    assert gs1._generate_barcode_b64("not gs1", "GS1_128") is None
    assert gs1._generate_barcode_b64("PL-261210-ABC123", "CODE128")


def test_no_fake_barcode_renderers_remain():
    from app.services import barcode_service
    assert not hasattr(gs1, "_generate_svg_barcode")
    svg = barcode_service._build_svg("PRD0A1B2C3D4E5F")
    assert "<rect" in svg and svg.count("<rect") > 20           # python-barcode Code 128, not the 7-bit look-alike
    assert "<svg" in barcode_service._build_svg("PRD0A1B2C3D4E5F", "QR")


@pytest.mark.asyncio
async def test_sscc_keeps_a_long_company_prefix():
    from types import SimpleNamespace

    class _DB:
        async def flush(self):
            return None

    cfg = SimpleNamespace(sscc_serial_counter=41, gs1_company_prefix="616400012", extension_digit=3)
    code, ext, serial, check = await gs1.generate_sscc(_DB(), cfg)
    assert code.startswith("3616400012") and len(code) == 18 and br.valid_check_digit(code) and len(serial) == 7


def test_request_sanitizer_keeps_the_gs1_separator():
    """A keyboard-wedge GS1-128 scan posted in a JSON body keeps its GS (FNC1) separators; other control chars go."""
    from app.core.input_sanitizer import _sanitize_value
    scan = f"]C101{GTIN}10POVU-L2612\x1d17281201"
    assert _sanitize_value({"item_code": scan}) == {"item_code": scan}
    assert _sanitize_value("a\x01b\x1fc\x7f") == "abc"
