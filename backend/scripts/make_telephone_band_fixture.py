"""Deterministically derive tests/fixtures/audio/call_en_order_telephone.wav from call_en_order.wav:
8 kHz mono, band-limited to 300-3400 Hz, plus white noise at ~20 dB SNR (seeded). Needs numpy + scipy (dev only).
Run: python backend/scripts/make_telephone_band_fixture.py [SRC.wav OUT.wav]   (names relative to tests/fixtures/audio)"""
import sys
import wave
from pathlib import Path

import numpy as np
from scipy import signal

D = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "audio"
SRC, OUT = (D / sys.argv[1], D / sys.argv[2]) if len(sys.argv) == 3 else (D / "call_en_order.wav", D / "call_en_order_telephone.wav")

with wave.open(str(SRC), "rb") as w:
    rate, ch = w.getframerate(), w.getnchannels()
    x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64)
if ch > 1:
    x = x.reshape(-1, ch).mean(axis=1)
x = signal.resample_poly(x, 8000, rate)
sos = signal.butter(6, [300, 3400], btype="bandpass", fs=8000, output="sos")
x = signal.sosfiltfilt(sos, x)
rng = np.random.default_rng(20261210)
noise_rms = np.sqrt(np.mean(x ** 2)) / 10 ** (20 / 20)
x = x + rng.normal(0, noise_rms, x.shape)
x = np.clip(x / max(1.0, np.abs(x).max() / 32000) , -32768, 32767)
with wave.open(str(OUT), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
    w.writeframes(x.astype("<i2").tobytes())
print(OUT, OUT.stat().st_size)
