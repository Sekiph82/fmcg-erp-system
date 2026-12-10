"""Fake camera feed for Chromium (--use-file-for-fake-video-capture): a GS1-128 case label rendered by the backend's
own GS1 encoding (FNC1 start + separator), as a Y4M (I420) clip."""
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[7] / "backend"))
import barcode as bc  # noqa: E402
from barcode.writer import ImageWriter  # noqa: E402
from PIL import Image  # noqa: E402

from app.services import barcode_resolver as br  # noqa: E402

here = Path(__file__).parent
codes = json.loads((here / "codes.json").read_text())
data = br.element_string(br.parse_gs1(f"(01){codes['gtin14']}(10){codes['lot_a']}(17){codes['exp']}"), separator=br.FNC1)
buf = io.BytesIO()
bc.get_barcode_class("gs1_128")(data, writer=ImageWriter()).write(buf, options={"module_width": 0.25, "module_height": 10, "quiet_zone": 6, "write_text": False})
label = Image.open(buf).convert("L")
W, H = 1280, 720
label.thumbnail((W - 40, H - 40))
frame = Image.new("L", (W, H), 255)
frame.paste(label, ((W - label.width) // 2, (H - label.height) // 2))
frame.convert("RGB").save(here / "camera_frame.png")
y = frame.tobytes()
uv = bytes([128]) * ((W // 2) * (H // 2))
with open(here / "camera_gs1_case_label.y4m", "wb") as f:
    f.write(f"YUV4MPEG2 W{W} H{H} F10:1 Ip A1:1 C420jpeg\n".encode())
    for _ in range(10):
        f.write(b"FRAME\n" + y + uv + uv)
print("ok", data.replace(br.FNC1, "<FNC1>"))
