"""Deterministically build tests/fixtures/audio/call_en_dialogue*.wav (re-score 27 item 4): a two-party POVU order call.

Two Windows speech-engine voices take turns (agent: Microsoft Zira, shop owner: Microsoft David) at different speaking rates, with
short gaps and one turn that starts before the previous one has ended (cross-talk), on a seeded street/shop background (pink noise
plus a low hum, ~15 dB SNR). Then the mix goes through the real narrowband phone codecs with ffmpeg: AMR-NB 12.2 kbit/s (GSM/3G,
Kenyan mobile calls) and G.711 mu-law (PSTN), each decoded to 8 kHz 16-bit. Synthetic voices, no real person recorded.
Windows only (System.Speech); needs numpy + scipy + ffmpeg (dev only). Run: python backend/scripts/make_dialogue_fixture.py
"""
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy import signal

D = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "audio"
RATE = 16000
# (voice, rate -10..10, text, gap before in seconds; a negative gap overlaps the previous turn)
TURNS = [
    ("Microsoft Zira Desktop", 0, "Good morning, this is the POVU sales desk. Am I speaking with the owner of Baraka Minimart?", 0.0),
    ("Microsoft David Desktop", 1, "Yes, speaking. I want to order more liquid detergent for the shop.", 0.35),
    ("Microsoft Zira Desktop", 0, "How many cartons of the large bottles do you need this week?", 0.30),
    ("Microsoft David Desktop", 3, "Send me fifteen cartons, and five cartons of the dish washing soap.", 0.25),
    ("Microsoft Zira Desktop", 1, "Fifteen cartons of liquid detergent and five cartons of dish washing soap. Will you pay by mobile money?", 0.30),
    ("Microsoft David Desktop", 2, "Yes, I will pay on delivery. Can the van come on Thursday afternoon?", -0.40),
    ("Microsoft Zira Desktop", 0, "Thursday afternoon is fine. Thank you, goodbye.", 0.30),
]
PS = """Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SelectVoice($args[0]); $s.Rate = [int]$args[1]
$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile($args[3], $f); $s.Speak($args[2]); $s.Dispose()
"""


def _read(p: Path) -> np.ndarray:
    with wave.open(str(p), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (RATE, 1, 2), p
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64)


def _write(p: Path, x: np.ndarray, rate: int = RATE) -> None:
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(np.clip(x, -32768, 32767).astype("<i2").tobytes())


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        ps = t / "say.ps1"
        ps.write_text(PS, encoding="utf-8")
        parts = []
        for i, (voice, rate, text, _gap) in enumerate(TURNS):
            out = t / f"turn{i}.wav"
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps), voice, str(rate), text, str(out)], check=True)
            parts.append(_read(out))
        # place the turns on one timeline: a negative gap starts the turn before the previous one ends
        starts, pos = [], 0
        for (_v, _r, _t, gap), x in zip(TURNS, parts):
            pos = max(0, pos + int(gap * RATE))
            starts.append(pos)
            pos += len(x)
        mix = np.zeros(pos + RATE // 2)
        for s, x in zip(starts, parts):
            mix[s:s + len(x)] += x
        rng = np.random.default_rng(20261221)
        white = rng.normal(0, 1, mix.shape)
        b, a = [0.049922035, -0.095993537, 0.050612699, -0.004408786], [1, -2.494956002, 2.017265875, -0.522189400]
        pink = signal.lfilter(b, a, white)
        hum = np.sin(2 * np.pi * 50 * np.arange(len(mix)) / RATE) * 0.3
        bg = pink / np.sqrt(np.mean(pink ** 2)) + hum
        speech_rms = np.sqrt(np.mean(mix[np.abs(mix) > 50] ** 2))
        mix = mix + bg / np.sqrt(np.mean(bg ** 2)) * speech_rms / 10 ** (15 / 20)
        mix = mix / max(1.0, np.abs(mix).max() / 30000)
        clean = D / "call_en_dialogue.wav"
        _write(clean, mix)
        ff = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
        subprocess.run(ff + ["-i", str(clean), "-ac", "1", "-ar", "8000", "-c:a", "libopencore_amrnb", "-b:a", "12.2k", str(t / "d.amr")], check=True)
        subprocess.run(ff + ["-i", str(t / "d.amr"), "-ac", "1", "-ar", "8000", "-sample_fmt", "s16", str(D / "call_en_dialogue_amrnb.wav")], check=True)
        subprocess.run(ff + ["-i", str(clean), "-ac", "1", "-ar", "8000", "-c:a", "pcm_mulaw", "-f", "wav", str(t / "d.mulaw.wav")], check=True)
        subprocess.run(ff + ["-i", str(t / "d.mulaw.wav"), "-ac", "1", "-ar", "8000", "-sample_fmt", "s16", str(D / "call_en_dialogue_g711.wav")], check=True)
    for n in ("call_en_dialogue.wav", "call_en_dialogue_amrnb.wav", "call_en_dialogue_g711.wav"):
        print(n, (D / n).stat().st_size)


if __name__ == "__main__":
    sys.exit(main())
