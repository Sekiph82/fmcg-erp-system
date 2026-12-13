# Speech-to-text on recorded human speech (re-score 24 discrepancy: the phone fixture was a synthetic voice)

- Fixture: `backend/tests/fixtures/audio/recorded_en_jfk_1961.wav` — John F. Kennedy, inaugural address 1961 (public domain, US government
  work), from openai/whisper `tests/jfk.flac` (commit 86098128, git blob e44b7c13 verified with `git hash-object`), downloaded 2026-12-13
  with the owner's approval; 16 kHz mono via ffmpeg. Telephone copy (8 kHz, 300-3400 Hz, ~20 dB SNR seeded noise) from
  `backend/scripts/make_telephone_band_fixture.py` (now takes SRC/OUT; re-running it without arguments rebuilt the old telephone fixture
  byte-identical). Provenance table: `backend/tests/fixtures/audio/README.md`.
- Test: `test_local_transcription_of_recorded_human_speech[recorded_clean|recorded_telephone_band]` in
  `backend/tests/test_m52_re21_local_whisper.py` — faster-whisper 1.1.1 small (pinned in requirements-media.txt), offline model cache,
  word error rate against the known sentence: clean 0.000 (limit 0.10), telephone band limit 0.20.
- Result `pytest_host.txt`: **7 passed, 0 skipped** (whole whisper file).
