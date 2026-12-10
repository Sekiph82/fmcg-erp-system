"""Render the label symbols the backend produces as PNG (python-barcode ImageWriter / qrcode) for decoding."""
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[7] / "backend"))
import barcode as bc  # noqa: E402
import qrcode  # noqa: E402
from barcode.writer import ImageWriter  # noqa: E402

from app.services import barcode_resolver as br  # noqa: E402
from app.services.gs1_service import build_gs1_ai_string  # noqa: E402

out = Path(__file__).parent
hr, raw = build_gs1_ai_string("06164000000010", "POVU-L2612", date(2028, 12, 1))
cases = {
    "gs1_128_lot": ("gs1_128", br.element_string(br.parse_gs1(hr), separator=br.FNC1), "0106164000000010" + "10POVU-L2612\x1d17281201"),
    "gs1_128_sscc": ("gs1_128", "00" + "36164000123456789" + str(br.gs1_check_digit("36164000123456789")), None),
    "gs1_128_weight": ("gs1_128", br.element_string(br.parse_gs1("(10)RM-LABSA-7(3103)012400"), separator=br.FNC1), "10RM-LABSA-7\x1d3103012400"),
    "ean13": ("ean13", "616400000001", "6164000000010"),
    "code128_prepared_lot": ("code128", "PL-261210-A1B2C3", "PL-261210-A1B2C3"),
}
expect = {}
for name, (kind, data, want) in cases.items():
    sym = bc.get_barcode_class(kind)(data, writer=ImageWriter())
    sym.save(str(out / name), options={"module_width": 0.3, "module_height": 12, "quiet_zone": 8, "write_text": False})
    expect[name + ".png"] = want if want is not None else data
qrcode.make(hr).save(out / "qr_gs1_hr.png")
expect["qr_gs1_hr.png"] = hr
(out / "expected.json").write_text(json.dumps(expect, indent=1))
print(json.dumps({k: v.replace("\x1d", "<GS>") for k, v in expect.items()}, indent=1))
