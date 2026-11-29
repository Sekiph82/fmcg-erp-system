"""M52 remediation R-D12..R-D15: per-provider post state machines (success, pending, fail, retry, delete) for LinkedIn, YouTube,
X, Facebook and Instagram; X and LinkedIn publish quotas from the documented headers and limits; LinkedIn Document and Poll
posts; TikTok metrics blocked-by-design. Local social simulator, synthetic POVU data. DB-backed tests need M49_DB=1 (disposable
PostgreSQL); the rule tests at the top run without it. Written, not run in the M52 remediation batch."""
import pytest
from fastapi import HTTPException

from app.services import social_formats as sf
from app.services import social_flows as fl
from tests.m49_social_helpers import (ALICE, CDN, DB, IMG1, IMG3, VID, _dispose_engine, act, calls, ctl, drive, make_post, sim)  # noqa: F401

YT = {"title": "POVU AllClean 1 L demo", "made_for_kids": False, "tags": ["povu", "cleaning"]}
DOC = {"url": f"{CDN}/docs/povu-catalogue.pdf", "kind": "document", "content_type": "application/pdf", "size_bytes": 2 * 1024 * 1024}
POLL = {"poll_question": "Which POVU pouch size do you buy most?", "poll_options": ["500 g", "1 kg", "5 kg"], "poll_duration": "SEVEN_DAYS"}


@pytest.fixture(autouse=True)
def _quota(monkeypatch):
    from app.core.config import settings
    monkeypatch.setitem(settings.__dict__, "X_POSTS_PER_DAY", 1000)
    monkeypatch.setitem(settings.__dict__, "LINKEDIN_POSTS_PER_DAY", 1000)


async def _clear_quota(db, network):
    from sqlalchemy import delete
    from app.models.m49_social import SocialQuotaUse
    await db.execute(delete(SocialQuotaUse).where(SocialQuotaUse.network == network))
    await db.commit()


# ── rules (no database) ───────────────────────────────────────────────────────────────────────────

def test_linkedin_document_and_poll_formats_are_available_with_documented_limits():
    cap = {f["key"]: f for f in sf.capabilities("linkedin")["formats"]}
    assert cap["document"]["available"] and cap["poll"]["available"] and "100 MB" in cap["document"]["note"]
    assert not sf.validate("linkedin", "document", "POVU catalogue", [DOC], None, {"title": "POVU catalogue 2026"})
    assert any("title" in p for p in sf.validate("linkedin", "document", "x", [DOC], None, {}))
    assert any("PDF" in p for p in sf.validate("linkedin", "document", "x", [{**DOC, "content_type": "image/png"}], None, {"title": "t"}))
    assert any("100 MB" in p for p in sf.validate("linkedin", "document", "x", [{**DOC, "size_bytes": 101 * 1024 * 1024}], None, {"title": "t"}))
    assert not sf.validate("linkedin", "poll", "Quick poll", [], None, POLL)
    assert any("question" in p for p in sf.validate("linkedin", "poll", "x", [], None, {**POLL, "poll_question": "q" * 141}))
    assert any("2-4 options" in p for p in sf.validate("linkedin", "poll", "x", [], None, {**POLL, "poll_options": ["only one"]}))
    assert any("2-4 options" in p for p in sf.validate("linkedin", "poll", "x", [], None, {**POLL, "poll_options": ["a", "b", "c", "d", "e"]}))
    assert any("2-4 options" in p for p in sf.validate("linkedin", "poll", "x", [], None, {**POLL, "poll_options": ["a", "b" * 31]}))
    assert any("ONE_DAY" in p for p in sf.validate("linkedin", "poll", "x", [], None, {**POLL, "poll_duration": "TWO_DAYS"}))
    assert sf.validate("linkedin", "poll", "x", [IMG1], None, POLL)                      # a poll takes no media


def test_x_quota_note_reads_the_documented_headers():
    note = fl.x_quota_note({"x-rate-limit-limit": "100", "x-rate-limit-remaining": "99", "x-rate-limit-reset": "1893456000",
                            "x-user-limit-24hour-limit": "17", "x-user-limit-24hour-remaining": "16", "x-user-limit-24hour-reset": "1893456000"})
    assert "99/100" in note and "16/17" in note and "24 h" in note
    assert fl.x_quota_note({}) is None


def test_tiktok_metrics_are_declared_blocked_by_design_with_the_official_source():
    assert "publicaly_available_post_id" in sf.capabilities("tiktok")["insights"]["note"] and "BLOCKED by design" in sf.capabilities("tiktok")["insights"]["note"]
    assert "SELF_ONLY" in fl.TIKTOK_NO_METRICS and "Get Post Status" in fl.TIKTOK_NO_METRICS


# ── LinkedIn: success / pending / fail / retry / delete + quota + Document + Poll ───────────────

@DB
@pytest.mark.asyncio
async def test_linkedin_state_machine_success_pending_fail_retry_delete(sim):
    from app.db.session import AsyncSessionLocal
    ctl(sim, li_asset_polls=0, li_post_polls=2)
    async with AsyncSessionLocal() as db:
        pid, _ = await make_post(db, "linkedin", fmt="text")
        await act(db, pid, "submit")
        out = await act(db, pid, "refresh")
        assert out["status"] == "PROCESSING"                                          # pending: PUBLISH_REQUESTED is not PUBLISHED
        out = await drive(db, pid)
        assert out["status"] == "PUBLISHED" and out["external_post_id"].startswith("urn:li:share:")          # success
        gone = await act(db, pid, "delete")                                          # delete
        assert gone["status"] == "DELETED" and out["external_post_id"] in sim["deleted"]
        ctl(sim, faults={"li_post": ["perm"]})
        pid, _ = await make_post(db, "linkedin", fmt="text")
        await act(db, pid, "submit")
        bad = await drive(db, pid)
        assert bad["status"] == "FAILED" and "w_organization_social" in bad["error"]                         # fail
        assert (await act(db, pid, "retry"))["status"] == "APPROVED"                                          # retry
        await act(db, pid, "submit")
        assert (await drive(db, pid))["status"] == "PUBLISHED"


@DB
@pytest.mark.asyncio
async def test_linkedin_document_post_uploads_waits_for_available_then_posts_with_title(sim):
    from app.db.session import AsyncSessionLocal
    ctl(sim, li_asset_polls=1, li_post_polls=0)
    async with AsyncSessionLocal() as db:
        pid, _ = await make_post(db, "linkedin", fmt="document", media=[DOC], fopts={"title": "POVU catalogue 2026"})
        out = await act(db, pid, "submit")
        assert out["status"] == "PROCESSING" and out["provider_ref"].startswith("urn:li:document:") and not calls(sim, "linkedin")   # no post before AVAILABLE
        assert (await drive(db, pid))["status"] == "PUBLISHED"
        media = calls(sim, "linkedin")[0]["json"]["content"]["media"]
        assert media["id"].startswith("urn:li:document:") and media["title"] == "POVU catalogue 2026"


@DB
@pytest.mark.asyncio
async def test_linkedin_poll_post_sends_the_documented_poll_body(sim):
    from app.db.session import AsyncSessionLocal
    ctl(sim, li_post_polls=0)
    async with AsyncSessionLocal() as db:
        pid, _ = await make_post(db, "linkedin", fmt="poll", fopts=POLL, text="POVU quick poll")
        await act(db, pid, "submit")
        assert (await drive(db, pid))["status"] == "PUBLISHED"
        poll = calls(sim, "linkedin")[0]["json"]["content"]["poll"]
        assert poll["question"] == POLL["poll_question"] and [o["text"] for o in poll["options"]] == ["500 g", "1 kg", "5 kg"]
        assert poll["settings"]["duration"] == "SEVEN_DAYS" and poll["settings"]["voteSelectionType"] == "SINGLE_VOTE"


@DB
@pytest.mark.asyncio
async def test_linkedin_daily_throttle_429_stops_further_posts_without_calling_linkedin(sim):
    from app.db.session import AsyncSessionLocal
    ctl(sim, li_post_polls=0, li_rate=1)
    async with AsyncSessionLocal() as db:
        try:
            pid, _ = await make_post(db, "linkedin", fmt="text")
            await act(db, pid, "submit")
            assert (await drive(db, pid))["status"] == "PUBLISHED"
            pid, _ = await make_post(db, "linkedin", fmt="text")                      # the simulator now answers 429
            await act(db, pid, "submit")
            out = await drive(db, pid)
            assert out["status"] == "FAILED" and out["fail_reason"] == "quota_exhausted" and "midnight UTC" in out["error"]
            ctl(sim, li_rate=1000)
            n = len(calls(sim, "linkedin"))
            pid, _ = await make_post(db, "linkedin", fmt="text")                      # our own counter refuses before any provider call
            await act(db, pid, "submit")
            assert (await drive(db, pid))["fail_reason"] == "quota_exhausted" and len(calls(sim, "linkedin")) == n
        finally:
            await _clear_quota(db, "linkedin")


# ── YouTube ─────────────────────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_youtube_state_machine_success_pending_fail_retry_delete(sim):
    from app.db.session import AsyncSessionLocal
    ctl(sim, yt_polls=2)
    async with AsyncSessionLocal() as db:
        pid, _ = await make_post(db, "youtube", fmt="video", media=[VID], fopts=YT)
        out = await act(db, pid, "submit")
        assert out["status"] == "PROCESSING" and out["external_post_id"] is None                  # pending: uploaded, still processing
        out = await drive(db, pid, 6)
        assert out["status"] == "PUBLISHED" and out["external_post_id"]                            # success
        gone = await act(db, pid, "delete")                                                       # delete (videos.delete)
        assert gone["status"] == "DELETED" and out["external_post_id"] in sim["deleted"] and out["external_post_id"] not in sim["yt_videos"]
        ctl(sim, yt_polls=0, yt_outcome="failed")
        pid, _ = await make_post(db, "youtube", fmt="video", media=[VID], fopts=YT)
        await act(db, pid, "submit")
        assert (await drive(db, pid))["status"] == "FAILED"                                        # fail
        ctl(sim, yt_outcome=None)
        assert (await act(db, pid, "retry"))["status"] == "APPROVED"                               # retry
        await act(db, pid, "submit")
        assert (await drive(db, pid))["status"] == "PUBLISHED"


# ── X ───────────────────────────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_x_state_machine_success_pending_fail_retry_delete(sim):
    from app.db.session import AsyncSessionLocal
    ctl(sim, x_media_polls=2)
    async with AsyncSessionLocal() as db:
        pid, _ = await make_post(db, "x", text="POVU Hand Wash Powder 1 kg: back in stock.")
        out = await act(db, pid, "submit")
        assert out["status"] == "PUBLISHED" and out["external_post_id"]                            # success
        assert any(h["event"] == "QUOTA" and "left in the 15 min window" in h["detail"] for h in out["history"])      # documented headers logged
        gone = await act(db, pid, "delete")                                                       # DELETE /2/tweets/{id}
        assert gone["status"] == "DELETED" and out["external_post_id"] in sim["deleted"]
        pid, _ = await make_post(db, "x", fmt="video", media=[VID])
        pend = await act(db, pid, "submit")
        assert pend["status"] == "PROCESSING" and pend["external_post_id"] is None                 # pending: media still processing
        ctl(sim, x_media_outcome="failed")
        pid, _ = await make_post(db, "x", fmt="video", media=[VID])
        await act(db, pid, "submit")
        bad = await drive(db, pid)
        assert bad["status"] == "FAILED" and bad["fail_reason"] == "media_failed"                  # fail
        ctl(sim, x_media_outcome=None, x_media_polls=0)
        assert (await act(db, pid, "retry"))["status"] == "APPROVED"                               # retry
        await act(db, pid, "submit")
        assert (await drive(db, pid))["status"] == "PUBLISHED"


@DB
@pytest.mark.asyncio
async def test_x_publish_quota_from_our_limit_and_from_the_24h_header(sim, monkeypatch):
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        try:
            monkeypatch.setitem(settings.__dict__, "X_POSTS_PER_DAY", 0)                           # our configured daily limit is spent
            pid, _ = await make_post(db, "x", text="POVU AllClean 1 L.")
            n = len(calls(sim, "x"))
            out = await act(db, pid, "submit")
            assert out["status"] == "FAILED" and out["fail_reason"] == "quota_exhausted" and len(calls(sim, "x")) == n   # nothing sent
            monkeypatch.setitem(settings.__dict__, "X_POSTS_PER_DAY", 5)
            await _clear_quota(db, "x")
            ctl(sim, x_user_remaining=0)                                                           # X reports 0 left in the 24 h window
            pid, _ = await make_post(db, "x", text="POVU Dish Gel 500 ml.")
            assert (await act(db, pid, "submit"))["status"] == "PUBLISHED"                          # this one is still accepted
            n = len(calls(sim, "x"))
            pid, _ = await make_post(db, "x", text="POVU Hand Wash 1 kg.")
            out = await act(db, pid, "submit")                                                     # the header closed the gate locally
            assert out["status"] == "FAILED" and out["fail_reason"] == "quota_exhausted" and len(calls(sim, "x")) == n
        finally:
            await _clear_quota(db, "x")


# ── Facebook ────────────────────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_facebook_state_machine_success_pending_fail_retry_delete(sim):
    from app.db.session import AsyncSessionLocal
    ctl(sim, fb_polls=2)
    reel = [{**VID, "duration_sec": 30, "width": 1080, "height": 1920}]
    async with AsyncSessionLocal() as db:
        pid, _ = await make_post(db, "facebook", fmt="text")
        out = await act(db, pid, "submit")
        assert out["status"] == "PUBLISHED" and out["external_post_id"]                            # success
        gone = await act(db, pid, "delete")                                                       # DELETE /{post-id}
        assert gone["status"] == "DELETED" and out["external_post_id"] in sim["deleted"]
        pid, _ = await make_post(db, "facebook", fmt="reel", media=reel)
        pend = await act(db, pid, "submit")
        assert pend["status"] == "PROCESSING" and pend["external_post_id"] is None                 # pending: Reel processing
        ctl(sim, fb_polls=1, fb_outcome="upload_failed")
        pid, _ = await make_post(db, "facebook", fmt="story_video", media=[{**VID, "duration_sec": 20, "width": 1080, "height": 1920}])
        await act(db, pid, "submit")
        assert (await drive(db, pid))["status"] == "FAILED"                                        # fail
        ctl(sim, fb_outcome=None)
        assert (await act(db, pid, "retry"))["status"] == "APPROVED"                               # retry
        await act(db, pid, "submit")
        assert (await drive(db, pid))["status"] == "PUBLISHED"


# ── Instagram ───────────────────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_instagram_state_machine_success_pending_fail_retry_and_delete_rules(sim):
    from app.db.session import AsyncSessionLocal
    ctl(sim, processing_polls=2)
    async with AsyncSessionLocal() as db:
        pid, _ = await make_post(db, "instagram", fmt="image", media=[IMG1])
        out = await act(db, pid, "submit")
        assert out["status"] in ("SUBMITTED", "PROCESSING") and out["external_post_id"] is None    # pending: the container is not the post
        # delete of an in-flight post = cancel: the container is simply never published
        assert (await act(db, pid, "cancel"))["status"] == "CANCELLED"
        pid, _ = await make_post(db, "instagram", fmt="image", media=[IMG1])
        await act(db, pid, "submit")
        out = await drive(db, pid, 8)
        assert out["status"] == "PUBLISHED" and out["external_post_id"]                            # success
        with pytest.raises(HTTPException) as e:                                                   # delete of live media: no API call exists
            await act(db, pid, "delete")
        assert e.value.status_code == 409 and "no call that deletes" in e.value.detail
        ctl(sim, processing_polls=0, next_outcome={"status_code": "ERROR"})
        pid, _ = await make_post(db, "instagram", fmt="image", media=[IMG3])
        await act(db, pid, "submit")
        assert (await drive(db, pid))["status"] == "FAILED"                                        # fail
        ctl(sim, next_outcome=None)
        assert (await act(db, pid, "retry"))["status"] == "APPROVED"                               # retry
        await act(db, pid, "submit")
        assert (await drive(db, pid))["status"] == "PUBLISHED"


# ── TikTok (G02) ────────────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_tiktok_state_machine_success_pending_fail_retry_and_delete_rule(sim):
    from app.db.session import AsyncSessionLocal
    SELF = {"privacy_level": "SELF_ONLY", "consent": True}
    ctl(sim, processing_polls=2)
    async with AsyncSessionLocal() as db:
        pid, _ = await make_post(db, "tiktok", fmt="video", media=[VID], tiktok=SELF)
        out = await act(db, pid, "submit")
        assert out["status"] in ("SUBMITTED", "PROCESSING") and out["external_post_id"] is None    # pending: a publish_id is not a post
        out = await drive(db, pid, 8)
        assert out["status"] == "PUBLISHED"                                                        # success
        with pytest.raises(HTTPException) as e:                                                   # delete: the Content Posting API has no such call
            await act(db, pid, "delete")
        assert e.value.status_code == 409 and "no call that deletes" in e.value.detail
        assert (await drive(db, pid, 1))["status"] == "PUBLISHED"                                  # the refused delete changed nothing
        ctl(sim, processing_polls=0, next_outcome={"status": "FAILED", "fail_reason": "spam_risk_text"})
        pid, _ = await make_post(db, "tiktok", fmt="video", media=[VID], tiktok=SELF)
        await act(db, pid, "submit")
        assert (await drive(db, pid))["status"] == "FAILED"                                        # fail
        ctl(sim, next_outcome=None)
        assert (await act(db, pid, "retry"))["status"] == "APPROVED"                               # retry
        await act(db, pid, "submit")
        assert (await drive(db, pid))["status"] == "PUBLISHED"


# ── TikTok metrics (R-D12) ──────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_tiktok_private_post_metrics_refused_with_the_documented_reason(sim):
    """A private (SELF_ONLY) or inbox post has no public post id: the metrics read is blocked by design, with the reason shown."""
    from app.api.v1.endpoints import social_m49 as m
    from app.db.session import AsyncSessionLocal
    from app.models.crm import SocialPost
    async with AsyncSessionLocal() as db:
        pid, _ = await make_post(db, "tiktok", fmt="video", media=[VID],
                                 tiktok={"privacy_level": "SELF_ONLY", "consent": True})
        post = await db.get(SocialPost, pid)
        post.status, post.external_post_id = "PUBLISHED", None
        await db.commit()
        with pytest.raises(HTTPException) as e:
            await m.insights_refresh(pid, db, ALICE)
        assert e.value.status_code == 409 and "publicaly_available_post_id" in e.value.detail
