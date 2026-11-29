"""M52 R-E21: local faster-whisper transcription of a synthetic fixture (a generated 16 kHz WAV, no real recording).
Gated on the optional package (requirements-media.txt); skipped, not faked, when it or its model cache is missing."""
import io
import math
import struct
import wave

import pytest

pytest.importorskip("faster_whisper")

from app.services import transcription_pipeline_service as tp  # noqa: E402


def _tone_wav(seconds: float = 2.0, hz: float = 440.0, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * hz * i / rate))) for i in range(int(rate * seconds))))
    return buf.getvalue()


def test_local_engine_reports_available():
    assert any(e.get("key") == "local" and e.get("state") == "AVAILABLE" for e in tp.engines())


def test_local_transcription_runs_on_synthetic_audio():
    try:
        out = tp._local_run(_tone_wav(), "en")
    except (OSError, ConnectionError) as e:       # model weights not cached and no network
        pytest.skip(f"Whisper model not available offline: {e}")
    assert out["model"] == "faster-whisper-small" and out["language"] == "en"
    assert isinstance(out["segments"], list)        # a pure tone has no speech: empty or near-empty is the right answer
    for s in out["segments"]:
        assert set(s) >= {"start", "end", "text", "avg_logprob", "no_speech_prob"}


@pytest.mark.asyncio
async def test_undecodable_audio_ends_as_a_clean_engine_failure():
    """Bytes that are not audio must not surface a raw decoder exception from the pipeline."""
    with pytest.raises(tp.TxError) as e:
        await tp._run_engine("local", b"this is not an audio file", "call.wav", "en", False)
    assert e.value.code == "LOCAL_ENGINE_FAILED" and e.value.status_code == 422 and e.value.retryable is False
