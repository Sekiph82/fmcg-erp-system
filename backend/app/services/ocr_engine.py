"""M56.S03.T001 pluggable text recognition for receipts and supplier documents.

OCR_ENGINE selects the engine:
- ``rapidocr`` (default): RapidOCR 3.x on ONNX Runtime, PP-OCR models bundled in the wheel (already in requirements.txt).
- ``paddle_onnx``: PaddleOCR 3.x pipeline with ``engine="onnxruntime"`` (Apache-2.0) and PP-OCRv6 / latin PP-OCRv5 ONNX models
  staged offline at OCR_PADDLE_MODEL_DIR. Activation-only: the package and the models are not part of the default image and
  nothing is downloaded at run time; when they are absent status() says so and read() refuses (503).
- ``http``: an allow-listed internal OCR sidecar (e.g. a PP-StructureV3 container) behind internal_client(): POST {base}/ocr with
  the image as base64, answer {"lines": [{"text", "score", "box": [x0, y0, x1, y1]}]}.

read() takes image bytes (JPEG/PNG, byte and pixel caps checked first) and returns [{"text", "score", "box"}]; it blocks, so the
caller runs it in a worker thread (the http engine is async: use read_async()). The image is never written to disk.
"""
from __future__ import annotations

import base64
import io
import os
import threading

from app.core.config import settings

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 20_000_000
_lock = threading.Lock()
_engines: dict = {}


class OcrError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def engine_name() -> str:
    return (getattr(settings, "OCR_ENGINE", "") or "rapidocr").lower()


def status() -> dict:
    name = engine_name()
    try:
        if name == "rapidocr":
            import onnxruntime
            import rapidocr
            return {"engine": name, "available": True,
                    "detail": f"rapidocr {getattr(rapidocr, '__version__', '')} + onnxruntime {onnxruntime.__version__}"}
        if name == "paddle_onnx":
            import paddleocr  # noqa: F401  (activation-only dependency)
            d = settings.OCR_PADDLE_MODEL_DIR
            if not d or not os.path.isdir(d):
                return {"engine": name, "available": False, "detail": "PP-OCR ONNX models are not staged (OCR_PADDLE_MODEL_DIR)"}
            return {"engine": name, "available": True, "detail": f"paddleocr {getattr(paddleocr, '__version__', '')} (onnxruntime)"}
        if name == "http":
            ok = bool(settings.OCR_HTTP_URL)
            return {"engine": name, "available": ok, "detail": settings.OCR_HTTP_URL.split("//")[-1] if ok else "OCR_HTTP_URL is not set"}
        return {"engine": name, "available": False, "detail": "unknown OCR_ENGINE"}
    except Exception as e:
        return {"engine": name, "available": False, "detail": f"{type(e).__name__}: {e}"[:200]}


def load_image(data: bytes):
    """Checks the caps before decoding the pixels; → RGB PIL image."""
    from PIL import Image
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise OcrError(413, f"The picture must be 1 byte to {MAX_IMAGE_BYTES // (1024 * 1024)} MB.")
    if not (data.startswith(b"\xff\xd8\xff") or data.startswith(b"\x89PNG\r\n\x1a\n")):
        raise OcrError(415, "The picture must be a JPEG or PNG.")
    try:
        im = Image.open(io.BytesIO(data))
        w, h = im.size
        if w * h > MAX_PIXELS:
            raise OcrError(413, "The picture is too large (over 20 megapixels); take a smaller photo.")
        im.verify()
    except OcrError:
        raise
    except Exception:
        raise OcrError(415, "The picture is damaged or not a picture.")
    return Image.open(io.BytesIO(data)).convert("RGB")


def _box(points) -> list[float]:
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)]


def _rapid(img) -> list[dict]:
    import numpy as np
    with _lock:
        if "rapidocr" not in _engines:
            from rapidocr import RapidOCR
            _engines["rapidocr"] = RapidOCR()
        res = _engines["rapidocr"](np.asarray(img)[:, :, ::-1])
    txts, scores, boxes = list(res.txts or ()), list(res.scores or ()), list(res.boxes if res.boxes is not None else ())
    return [{"text": t, "score": round(float(scores[i]), 3) if i < len(scores) else None, "box": _box(boxes[i]) if i < len(boxes) else None}
            for i, t in enumerate(txts) if t and t.strip()]


def _paddle(img) -> list[dict]:
    import numpy as np
    st = status()
    if not st["available"]:
        raise OcrError(503, f"The PaddleOCR engine is not installed here ({st['detail']}).")
    with _lock:
        if "paddle" not in _engines:
            from paddleocr import PaddleOCR
            d = settings.OCR_PADDLE_MODEL_DIR
            _engines["paddle"] = PaddleOCR(engine="onnxruntime", text_detection_model_dir=os.path.join(d, "det"),
                                           text_recognition_model_dir=os.path.join(d, "rec"), use_doc_orientation_classify=False,
                                           use_doc_unwarping=False, use_textline_orientation=False)
        out = []
        for page in _engines["paddle"].predict(np.asarray(img)[:, :, ::-1]):
            r = page.json.get("res", page.json) if hasattr(page, "json") else page
            for t, s, b in zip(r.get("rec_texts", []), r.get("rec_scores", []), r.get("rec_boxes", [])):
                if t and t.strip():
                    out.append({"text": t, "score": round(float(s), 3), "box": [round(float(v), 1) for v in list(b)[:4]]})
    return out


def read(data: bytes) -> list[dict]:
    """Blocking engines (rapidocr, paddle_onnx). Never invents text: an empty list means nothing was read."""
    img = load_image(data)
    name = engine_name()
    if name == "rapidocr":
        return _rapid(img)
    if name == "paddle_onnx":
        return _paddle(img)
    raise OcrError(503, f"OCR engine {name} is not a local engine.")


async def read_async(data: bytes) -> list[dict]:
    from starlette.concurrency import run_in_threadpool
    if engine_name() != "http":
        return await run_in_threadpool(read, data)
    await run_in_threadpool(load_image, data)          # same caps before anything leaves the process
    if not settings.OCR_HTTP_URL:
        raise OcrError(503, "The OCR service is not configured.")
    from app.core.provider_http import internal_client
    async with internal_client(settings.OCR_HTTP_URL, timeout=120.0) as c:
        r = await c.post("/ocr", json={"image": base64.b64encode(data).decode()})
    if r.status_code != 200:
        raise OcrError(502, f"The OCR service answered {r.status_code}.")
    lines = (r.json() or {}).get("lines") or []
    return [{"text": str(x.get("text", "")), "score": x.get("score"), "box": x.get("box")}
            for x in lines if isinstance(x, dict) and str(x.get("text", "")).strip()]
