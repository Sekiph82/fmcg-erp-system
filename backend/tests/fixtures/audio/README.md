# Audio fixtures

| file | what | source |
|---|---|---|
| call_en_order.wav | 16 kHz mono, synthetic voice (Windows speech engine), English sales call | generated offline; no real person |
| call_en_order_telephone.wav | same call, 8 kHz, 300-3400 Hz, ~20 dB SNR seeded noise | `scripts/make_telephone_band_fixture.py` |
| recorded_en_jfk_1961.wav | 16 kHz mono 16-bit, **recorded human speech**: John F. Kennedy, inaugural address, 20 Jan 1961, "And so my fellow Americans, ask not what your country can do for you, ask what you can do for your country." (11 s) | US government work, public domain. Taken from `tests/jfk.flac` of https://github.com/openai/whisper (MIT repo; commit 86098128c0b4f24f0e2aa2994de830614b474227, git blob e44b7c13897eae7f78beb220c61fe77429a3961d, 1,152,693 bytes, downloaded 2026-12-13 with the owner's approval), converted: `ffmpeg -i jfk.flac -ac 1 -ar 16000 -sample_fmt s16` |
| recorded_en_jfk_1961_telephone.wav | the recording at 8 kHz, 300-3400 Hz, ~20 dB SNR seeded noise | `python backend/scripts/make_telephone_band_fixture.py recorded_en_jfk_1961.wav recorded_en_jfk_1961_telephone.wav` |
