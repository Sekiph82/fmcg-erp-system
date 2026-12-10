"""M52 LM-3: a synthetic camera feed for Chromium's fake video capture (--use-file-for-fake-video-capture).

Writes a short Y4M video (YUV 4:2:0, grey) that shows one EAN-13 barcode of a POVU product, so the camera scanner
(BarcodeScanButton: native BarcodeDetector or the zxing-wasm ponyfill) decodes a real image from getUserMedia.
Synthetic data only: the default code is a GS1 restricted-circulation number (prefix 200), not a real GTIN.

    python backend/scripts/m52_fake_camera_y4m.py OUT.y4m [--code 2005200000018] [--label TEXT] [--frames 10]
"""
import argparse
import sys

from PIL import Image, ImageDraw

L = ["0001101", "0011001", "0010011", "0111101", "0100011", "0110001", "0101111", "0111011", "0110111", "0001011"]
R = ["".join("1" if b == "0" else "0" for b in c) for c in L]
G = [c[::-1] for c in R]
PARITY = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG", "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"]


def check_digit(d12: str) -> str:
    s = sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(d12))
    return str((10 - s % 10) % 10)


def ean13_modules(code: str) -> str:
    if len(code) != 13 or not code.isdigit() or check_digit(code[:12]) != code[12]:
        raise ValueError(f"not a valid EAN-13: {code}")
    left = "".join((L if p == "L" else G)[int(c)] for p, c in zip(PARITY[int(code[0])], code[1:7]))
    right = "".join(R[int(c)] for c in code[7:])
    return "101" + left + "01010" + right + "101"


def frame(code: str, label: str, w: int, h: int) -> Image.Image:
    img = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(img)
    mods = ean13_modules(code)
    mw = max(2, (w - 80) // (len(mods) + 22))   # 11 quiet modules each side
    x0 = (w - mw * len(mods)) // 2
    top, bottom = h // 4, h // 4 + h // 2
    for i, m in enumerate(mods):
        if m == "1":
            draw.rectangle([x0 + i * mw, top, x0 + (i + 1) * mw - 1, bottom], fill=0)
    draw.text((x0, bottom + 8), code, fill=0)
    draw.text((x0, top - 20), label, fill=0)
    return img


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--code", default="2005200000018")
    ap.add_argument("--label", default="POVU laundry detergent 1 kg (synthetic)")
    ap.add_argument("--frames", type=int, default=10)
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--height", type=int, default=480)
    a = ap.parse_args()
    y = frame(a.code, a.label, a.width, a.height).tobytes()
    uv = bytes([128]) * ((a.width // 2) * (a.height // 2))
    with open(a.out, "wb") as f:
        f.write(f"YUV4MPEG2 W{a.width} H{a.height} F10:1 Ip A1:1 C420jpeg\n".encode())
        for _ in range(a.frames):
            f.write(b"FRAME\n" + y + uv + uv)
    print(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
