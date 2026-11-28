"""M52 R-C11 (AU-7): per-provider normalise + SHA-256 test vectors from the providers' documented normalisation examples.
Pure functions, no database, no network. Written, not run in the M52 remediation batch."""
import hashlib
import json
import pathlib

import pytest

from app.services import ads_adapters as ads

VECTORS = json.loads((pathlib.Path(__file__).parent / "vectors" / "audience_hash_vectors.json").read_text(encoding="utf-8"))["vectors"]


def produced(v: dict) -> str:
    """The value our adapters would send for this provider and field."""
    p, f, raw = v["provider"], v["field"], v["input"]
    if f == "email":
        return ads.hash_email_google(raw) if p == "google" else ads.hash_email(raw)
    return ads.hash_phone(raw, plus=p in ("google", "tiktok"))      # Meta sends digits, Google and TikTok E.164 with +


@pytest.mark.parametrize("v", VECTORS, ids=lambda v: f"{v['provider']}-{v['field']}-{v['normalised']}")
def test_vector_digest_is_the_hash_of_the_documented_normal_form(v):
    assert hashlib.sha256(v["normalised"].encode()).hexdigest() == v["sha256"]


@pytest.mark.parametrize("v", VECTORS, ids=lambda v: f"{v['provider']}-{v['field']}-{v['normalised']}")
def test_adapter_output_equals_the_vector(v):
    assert produced(v) == v["sha256"]


def test_every_provider_and_field_has_a_vector():
    assert {(v["provider"], v["field"]) for v in VECTORS} >= {
        ("meta", "email"), ("meta", "phone"), ("google", "email"), ("google", "phone"), ("linkedin", "email"),
        ("tiktok", "email"), ("tiktok", "phone")}


def test_unusable_input_is_dropped_not_hashed():
    assert ads.hash_email("not-an-email") is None and ads.hash_email_google("") is None
    assert ads.hash_phone("abc", plus=True) is None


def test_gmail_dots_google_only_and_googlemail_alias():
    assert ads.hash_email_google("a.b.c@googlemail.com") == ads.hash_email_google("abc@googlemail.com")
    assert ads.hash_email("a.b@gmail.com") != ads.hash_email("ab@gmail.com")           # Meta / LinkedIn / TikTok keep the dots


# ── per-provider hash variant in audience sync (Google gmail dot rule); no database, no network ──────────────

@pytest.mark.asyncio
async def test_google_members_are_sent_with_the_google_normalised_hash_other_providers_keep_the_shared_one(monkeypatch):
    from types import SimpleNamespace
    from app.services import audience_sync_adapters as ad

    email = "Povu.Buyer@Gmail.com"
    row = {"e": ads.hash_email(email), "eg": ads.hash_email_google(email), "p": None, "pn": None}
    assert row["e"] != row["eg"]                                                         # a dotted gmail address differs per provider
    sent = []

    async def fake_send(adapter, req, safe=True):
        sent.append(req.json)
        return {}, {}

    monkeypatch.setattr(ad, "_adapter", lambda provider: SimpleNamespace(_url=lambda p: "http://x/" + p))
    monkeypatch.setattr(ad, "send", fake_send)
    await ad._members("google", "123-456-7890", "customers/1/userLists/9", [row], "REMOVE", "")
    assert sent[-1]["audienceMembers"][0]["userData"]["userIdentifiers"][0] == {"emailAddress": row["eg"]}
    await ad._members("google", "123-456-7890", "customers/1/userLists/9", [{"e": row["e"], "p": None}], "REMOVE", "")
    assert sent[-1]["audienceMembers"][0]["userData"]["userIdentifiers"][0] == {"emailAddress": row["e"]}   # no variant yet: the shared hash
    await ad._members("linkedin", "1", "55", [row], "REMOVE", "")
    assert sent[-1]["elements"][0]["userIds"][0]["idValue"] == row["e"]                  # LinkedIn keeps the shared hash


@pytest.mark.asyncio
async def test_missing_google_variant_is_computed_from_the_audience_on_the_next_sync():
    from types import SimpleNamespace
    from app.services import audience_sync_service as svc

    dotted, plain = "Povu.Buyer@gmail.com", "shop@povu.example"

    class FakeDB:
        async def execute(self, *_a, **_k):
            return SimpleNamespace(scalars=lambda: [dotted, plain])

        async def flush(self):
            pass

    m1 = SimpleNamespace(email_sha256=ads.hash_email(dotted), email_sha256_google=None)
    m2 = SimpleNamespace(email_sha256=ads.hash_email(plain), email_sha256_google=None)
    gone = SimpleNamespace(email_sha256="f" * 64, email_sha256_google=None)             # no longer in the audience: shared hash stays
    have = {m.email_sha256: m for m in (m1, m2, gone)}
    await svc._fill_google(FakeDB(), SimpleNamespace(provider="google", audience_id=1), have)
    assert m1.email_sha256_google == ads.hash_email_google(dotted) != m1.email_sha256
    assert m2.email_sha256_google == m2.email_sha256 == ads.hash_email_google(plain)
    assert gone.email_sha256_google == "f" * 64
    other = SimpleNamespace(email_sha256="a" * 64, email_sha256_google=None)
    await svc._fill_google(FakeDB(), SimpleNamespace(provider="meta", audience_id=1), {"a": other})
    assert other.email_sha256_google is None                                            # only Google has a variant
