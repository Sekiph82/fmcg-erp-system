"""M52 remediation R-B7..R-B10: creative formats, provider review states, async asset upload with polling, Retry-After.

Contract tests against the local ads simulator (synthetic POVU data, provider_client egress only, no database): each format
is built through the real adapter builders and the simulator asserts the documented request shape; a wrong shape is refused
by the simulator, so a passing test means the shape is accepted. Two-person approval and spend caps are not re-tested here:
a format is only a different `spec` of the same paused-draft tree that the M48/M49 lifecycle tests already gate.
Written, not run in the M52 remediation batch (no suites allowed there)."""
import json
from decimal import Decimal

import pytest

from app.services import ads_adapters as ads
from app.services import ads_creatives as cr
from tests.m48_ads_support import ACCOUNTS, control, fault, sim, sim_objects  # noqa: F401

CAROUSEL_IMG = [f"https://povu-demo.test/img/allclean-{i}.jpg" for i in range(3)]
GA = {"final_url": "https://povu-demo.test/hand-wash", "cpc_bid": "12.50", "business_name": "POVU",
      "headlines": ["POVU Hand Wash Powder", "1 kg Pouch Value Pack"], "descriptions": ["POVU Hand Wash Powder 1 kg pouch."]}
SPECS = {
    ("meta", "carousel"): ("OUTCOME_TRAFFIC", {"format": "carousel", "page_id": "100200300", "link": "https://povu-demo.test/allclean",
                                               "message": "POVU AllClean range", "country": "KE", "card_links": [f"https://povu-demo.test/p/{i}" for i in range(3)],
                                               "card_images": CAROUSEL_IMG, "card_titles": ["AllClean 1 L", "Hand Wash 1 kg", "Dish Soap"]}),
    ("google", "rda"): ("DISPLAY", {**GA, "format": "rda", "long_headline": "POVU Hand Wash Powder for every home and shop",
                                    "marketing_image_assets": ["customers/4445556666/assets/11"], "square_image_assets": ["customers/4445556666/assets/12"]}),
    ("google", "demand_gen_carousel"): ("DEMAND_GEN", {"format": "demand_gen_carousel", "final_url": "https://povu-demo.test/hand-wash",
                                                       "business_name": "POVU", "logo_asset": "customers/4445556666/assets/20", "headline": "POVU Hand Wash",
                                                       "description": "1 kg pouch for homes and shops.", "cta_text": "Shop now",
                                                       "carousel_card_assets": ["customers/4445556666/assets/21", "customers/4445556666/assets/22"]}),
    ("google", "pmax"): ("PERFORMANCE_MAX", {"format": "pmax", "final_url": "https://povu-demo.test/hand-wash", "business_name": "POVU",
                                             "headlines": ["POVU Hand Wash", "1 kg Pouch", "For Every Home"],
                                             "long_headlines": ["POVU Hand Wash Powder 1 kg pouch for homes and shops"],
                                             "descriptions": ["Clean hands, fair price.", "1 kg pouch value pack."],
                                             "marketing_image_assets": ["customers/4445556666/assets/11"],
                                             "square_image_assets": ["customers/4445556666/assets/12"], "logo_assets": ["customers/4445556666/assets/20"]}),
    ("google", "demand_gen_video"): ("DEMAND_GEN", {"format": "demand_gen_video", "final_url": "https://povu-demo.test/hand-wash",
                                                    "business_name": "POVU", "headlines": ["POVU Hand Wash 1 kg"],
                                                    "long_headlines": ["POVU Hand Wash Powder for every home and shop"],
                                                    "descriptions": ["1 kg pouch value pack."], "logo_assets": ["customers/4445556666/assets/20"],
                                                    "video_assets": ["customers/4445556666/assets/999"]}),
    ("linkedin", "carousel"): ("WEBSITE_VISIT", {"format": "carousel", "share_urn": "urn:li:share:7001", "geo_urn": "urn:li:geo:100710459", "unit_cost": "4.00"}),
    ("linkedin", "single_video"): ("WEBSITE_VISIT", {"format": "single_video", "share_urn": "urn:li:share:7002", "geo_urn": "urn:li:geo:100710459", "unit_cost": "4.00"}),
    ("tiktok", "carousel_ads"): ("TRAFFIC", {"format": "carousel_ads", "location_ids": ["192950"], "identity_id": "povu-identity-1", "image_ids": ["i1", "i2", "i3"],
                                             "music_id": "7001povu", "ad_text": "POVU AllClean range.", "landing_page_url": "https://povu-demo.test/allclean"}),
    # formats built on objects made inside the platform (simulator fixtures: Instant Experience, sponsored conversation, Spark code)
    ("meta", "collection"): ("OUTCOME_TRAFFIC", {"format": "collection", "page_id": "100200300", "message": "POVU AllClean range", "country": "KE",
                                                 "headline": "Shop POVU AllClean", "canvas_id": "1771000000000001", "product_set_id": "1881000000000001"}),
    ("linkedin", "message_ad"): ("WEBSITE_VISIT", {"format": "message_ad", "conversation_urn": "urn:li:sponsoredConversation:9001",
                                                   "geo_urn": "urn:li:geo:100710459", "unit_cost": "0.40"}),
    ("tiktok", "spark_ads"): ("TRAFFIC", {"format": "spark_ads", "location_ids": ["192950"], "identity_id": "povu-creator-identity-1",
                                          "tiktok_item_id": "7311000000000000001", "landing_page_url": "https://povu-demo.test/allclean"}),
}


async def build(provider: str, objective: str, spec: dict, tag: str = "povu-t") -> dict:
    """Create the whole paused tree through the real builders (what ads_service._submit sends)."""
    b, a, ids = ads.BUILDERS[provider], ads.ADAPTERS[provider], {}
    for lv in ads.tree_levels(provider, spec):
        x = {"account": ACCOUNTS[provider][0], "name": f"POVU {lv} ({tag})", "tag": tag, "objective": objective,
             "budget": Decimal("60"), "currency": ACCOUNTS[provider][1], "spec": spec, "ids": ids}
        body, headers = await ads.send(a, b.create(lv, x), safe=False)
        ids[lv] = b.parse_create(lv, body, headers)
    return ids


async def calls() -> list:
    return await control("/_control/calls")


# ── R-B7 formats ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key", list(SPECS))
def test_every_built_format_passes_local_checks_and_wrong_ones_do_not(key):
    prov, fmt = key
    obj, spec = SPECS[key]
    assert ads.check_spec(prov, obj, spec, Decimal("60"), ACCOUNTS[prov][1]) == []
    assert cr.FORMATS[prov][fmt]["built"]
    broken = {k: v for k, v in spec.items() if k not in ("card_images", "marketing_image_assets", "carousel_card_assets", "image_ids", "share_urn",
                                                          "video_assets", "canvas_id", "conversation_urn", "tiktok_item_id")}
    assert ads.check_spec(prov, obj, broken, Decimal("60"), ACCOUNTS[prov][1])


def test_every_listed_format_is_built_and_an_unknown_one_refused():
    """Collection, Message ads and Spark Ads were listed disabled until 2026-12-10; every listed format is built now."""
    assert all(f["built"] and f["reason"] is None for p in cr.FORMATS for f in cr.catalogue(p))
    assert {"link", "carousel", "video", "collection"} <= {f["key"] for f in cr.catalogue("meta")}
    assert {f["key"] for f in cr.catalogue("linkedin")} == {"existing_post", "carousel", "single_video", "message_ad"}
    assert "spark_ads" in {f["key"] for f in cr.catalogue("tiktok")}
    assert any("no creative format" in p for p in ads.check_spec("meta", "OUTCOME_TRAFFIC", {"format": "story"}, Decimal("60"), "KES"))


def test_carousel_card_count_and_google_format_objective_pairing():
    obj, spec = SPECS[("meta", "carousel")]
    one = {**spec, "card_links": spec["card_links"][:1], "card_images": spec["card_images"][:1], "card_titles": spec["card_titles"][:1]}
    assert any("2-10 cards" in p for p in ads.check_spec("meta", obj, one, Decimal("60"), "KES"))
    obj, spec = SPECS[("google", "rda")]
    assert any("DISPLAY objective" in p for p in ads.check_spec("google", "SEARCH", spec, Decimal("60"), "KES"))
    assert any("2–10 carousel card" in p for p in ads.check_spec("google", "DEMAND_GEN", {
        **SPECS[("google", "demand_gen_carousel")][1], "carousel_card_assets": ["customers/1/assets/1"]}, Decimal("60"), "KES"))
    assert any("2-35" in p for p in ads.check_spec("tiktok", "TRAFFIC", {**SPECS[("tiktok", "carousel_ads")][1], "image_ids": ["i1"]}, Decimal("60"), "KES"))


@pytest.mark.asyncio
async def test_meta_carousel_child_attachments_shape_is_accepted_and_a_bad_card_refused(sim):
    obj, spec = SPECS[("meta", "carousel")]
    ids = await build("meta", obj, spec)
    sent = next(c for c in await calls() if c.get("edge") == "adcreatives")
    import json
    story = json.loads(sent["form"]["object_story_spec"])
    cards = story["link_data"]["child_attachments"]
    assert len(cards) == 3 and {"link", "picture", "name", "call_to_action"} <= set(cards[0]) and story["page_id"] == "100200300"
    assert ids["AD"]
    bad = {**spec, "card_images": ["http://insecure.test/x.jpg"] * 3}                       # simulator refuses a non-https picture
    with pytest.raises(ads.AdsError) as e:
        await build("meta", obj, bad)
    assert e.value.kind == "VALIDATION"


@pytest.mark.asyncio
async def test_meta_video_ad_needs_a_ready_uploaded_video(sim):
    await control("/_control", {"video_polls": 2})
    ref = await cr.create_asset("meta", "meta_video", "1001", {"url": "https://povu-demo.test/v/allclean.mp4", "title": "POVU AllClean"})
    spec = {"format": "video", "page_id": "100200300", "link": "https://povu-demo.test/allclean", "message": "POVU AllClean 1 L",
            "country": "KE", "video_id": ref, "thumbnail_url": "https://povu-demo.test/v/allclean.jpg"}
    with pytest.raises(ads.AdsError):                                                         # still processing: Meta refuses the ad
        await build("meta", "OUTCOME_TRAFFIC", spec)
    st1 = await cr.poll_asset("meta", "meta_video", "1001", ref, tries=1, delay=0)
    assert st1["state"] == "PROCESSING"
    st2 = await cr.poll_asset("meta", "meta_video", "1001", ref, tries=3, delay=0)
    assert st2["state"] == "READY"
    ids = await build("meta", "OUTCOME_TRAFFIC", spec)
    import json
    vd = json.loads(next(c for c in await calls() if c.get("edge") == "adcreatives" and "video_data" in c["form"]["object_story_spec"])["form"]["object_story_spec"])["video_data"]
    assert vd["video_id"] == ref and vd["image_url"].endswith(".jpg") and vd["call_to_action"]["type"] == "LEARN_MORE" and ids["AD"]


@pytest.mark.asyncio
@pytest.mark.parametrize("key", [("google", "rda"), ("google", "demand_gen_carousel"), ("linkedin", "carousel"), ("linkedin", "single_video"),
                                 ("tiktok", "carousel_ads")])
async def test_other_provider_formats_are_accepted_by_the_simulator(key, sim):
    prov, fmt = key
    obj, spec = SPECS[key]
    ids = await build(prov, obj, spec)
    assert all(ids.values())
    sent = [c for c in await calls() if c.get("provider") == prov]
    if prov == "google":
        ad = next(c for c in sent if c.get("service") == "adGroupAds")["body"]["operations"][0]["create"]["ad"]
        assert ("responsiveDisplayAd" if fmt == "rda" else "demandGenCarouselAd") in ad
    if prov == "tiktok":
        c = next(c for c in sent if c.get("create") == "ad")["json"]["creatives"][0]
        assert c["ad_format"] == "CAROUSEL_ADS" and len(c["image_ids"]) == 3 and c["music_id"] and "video_id" not in c
    if prov == "linkedin":
        assert next(c for c in sent if c.get("collection") == "creatives")["json"]["content"]["reference"] == spec["share_urn"]


@pytest.mark.asyncio
async def test_performance_max_asset_group_is_created_atomically_with_its_assets(sim):
    """PMax tree = budget, PERFORMANCE_MAX campaign, then ONE googleAds:mutate with text assets, the asset group and links."""
    obj, spec = SPECS[("google", "pmax")]
    assert ads.tree_levels("google", spec) == ("BUDGET", "CAMPAIGN", "ADSET") and ads.level_label("google", "ADSET", spec) == "Asset group with assets"
    ids = await build("google", obj, spec)
    assert "/assetGroups/" in ids["ADSET"] and "-" not in ids["ADSET"].rsplit("/", 1)[-1]
    sent = [c for c in await calls() if c.get("provider") == "google"]
    camp = next(c for c in sent if c.get("service") == "campaigns")["body"]["operations"][0]["create"]
    assert camp["advertisingChannelType"] == "PERFORMANCE_MAX" and "maximizeConversions" in camp and "manualCpc" not in camp
    ops = next(c for c in sent if c.get("service") == "googleAds")["body"]["mutateOperations"]
    kinds = [next(iter(o)) for o in ops]
    assert kinds.index("assetGroupOperation") > kinds.index("assetOperation") and kinds[-1] == "assetGroupAssetOperation"
    fields = [o["assetGroupAssetOperation"]["create"]["fieldType"] for o in ops if "assetGroupAssetOperation" in o]
    assert fields.count("HEADLINE") == 3 and {"LONG_HEADLINE", "DESCRIPTION", "BUSINESS_NAME", "MARKETING_IMAGE", "SQUARE_MARKETING_IMAGE", "LOGO"} <= set(fields)
    objs = await sim_objects("google")
    links = [o for o in objs.values() if o.get("kind") == "asset_group_asset"]
    assert links and all(o["assetGroup"] == ids["ADSET"] and "/-" not in o["asset"] for o in links)    # temporary ids were resolved
    b = ads.BUILDERS["google"]
    x = {"account": ACCOUNTS["google"][0], "spec": spec, "ids": ids, "budget": Decimal("60")}
    body, _ = await ads.send(ads.ADAPTERS["google"], b.read("ADSET", ids["ADSET"], x), safe=True)
    assert b.parse_read("ADSET", body, x)["status"] == "PAUSED"                               # read back as an asset group


@pytest.mark.asyncio
async def test_performance_max_without_its_minimum_assets_is_refused_and_nothing_is_kept(sim):
    obj, spec = SPECS[("google", "pmax")]
    with pytest.raises(ads.AdsError) as e:
        await build("google", obj, {**spec, "logo_assets": []})          # local checks are skipped here: the provider must refuse
    assert "NOT_ENOUGH_LOGO_ASSET" in str(e.value)
    assert not [o for o in (await sim_objects("google")).values() if o.get("kind") in ("asset_group", "asset_group_asset")]


@pytest.mark.asyncio
async def test_performance_max_validate_tree_checks_the_whole_tree(sim):
    obj, spec = SPECS[("google", "pmax")]
    names = {lv: f"POVU {lv} (povu-v)" for lv in ("BUDGET", "CAMPAIGN", "ADSET")}
    x = {"account": ACCOUNTS["google"][0], "tag": "povu-v", "objective": obj, "budget": Decimal("60"), "currency": "KES", "spec": spec, "ids": {}}
    b = ads.BUILDERS["google"]
    body, _ = await ads.send(ads.ADAPTERS["google"], b.validate_tree(x, names), safe=True)
    assert not body.get("partialFailureError") and not await sim_objects("google")
    with pytest.raises(ads.AdsError):
        await ads.send(ads.ADAPTERS["google"], b.validate_tree({**x, "spec": {**spec, "headlines": spec["headlines"][:2]}}, names), safe=True)


@pytest.mark.asyncio
async def test_demand_gen_video_needs_a_linked_youtube_video_asset(sim):
    obj, spec = SPECS[("google", "demand_gen_video")]
    with pytest.raises(ads.AdsError) as e:                                   # the video asset does not exist in the account
        await build("google", obj, spec)
    assert "YouTube video asset" in str(e.value)
    assert cr.asset_problems("google_youtube_video", {"youtube_video_id": "short", "title": "POVU"})
    ref = await cr.create_asset("google", "google_youtube_video", "444-555-6666", {"youtube_video_id": "dQw4w9WgXcQ", "title": "POVU Hand Wash 15s"})
    assert ref.startswith("customers/4445556666/assets/")
    assert (await cr.poll_asset("google", "google_youtube_video", "444-555-6666", ref, 1, 0))["state"] == "READY"
    ids = await build("google", obj, {**spec, "video_assets": [ref]}, tag="povu-t2")   # the refused try left its campaign behind
    ad = [c for c in await calls() if c.get("service") == "adGroupAds"][-1]["body"]["operations"][0]["create"]["ad"]
    assert ad["demandGenVideoResponsiveAd"]["videos"] == [{"asset": ref}] and ids["AD"]


@pytest.mark.asyncio
async def test_google_search_ad_is_refused_in_a_display_campaign_shape(sim):
    """The simulator ties the ad type to the campaign channel: an RDA under a SEARCH tree is refused (wrong-shape guard)."""
    obj, spec = SPECS[("google", "rda")]
    with pytest.raises(ads.AdsError):
        await build("google", "SEARCH", spec)           # the builder takes the SEARCH path, simulator needs responsiveSearchAd


# ── R-B9 async assets ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_tiktok_video_and_image_upload_poll_to_ready_then_carousel_uses_them(sim):
    await control("/_control", {"video_polls": 2})
    vid = await cr.create_asset("tiktok", "tiktok_video", "7001", {"url": "https://povu-demo.test/v/hand-wash.mp4", "title": "POVU Hand Wash"})
    imgs = [await cr.create_asset("tiktok", "tiktok_image", "7001", {"url": u, "title": f"card {i}"}) for i, u in enumerate(CAROUSEL_IMG)]
    assert (await cr.poll_asset("tiktok", "tiktok_video", "7001", vid, 1, 0))["state"] == "PROCESSING"
    assert (await cr.poll_asset("tiktok", "tiktok_video", "7001", vid, 3, 0))["state"] == "READY"
    for i in imgs:
        assert (await cr.poll_asset("tiktok", "tiktok_image", "7001", i, 3, 0))["state"] == "READY"
    obj, spec = SPECS[("tiktok", "carousel_ads")]
    assert await build("tiktok", obj, {**spec, "image_ids": imgs})
    up = [c for c in await calls() if c.get("upload")]
    assert up[0]["json"]["upload_type"] == "UPLOAD_BY_URL" and up[0]["json"]["video_url"].startswith("https://")


@pytest.mark.asyncio
async def test_failed_video_processing_is_reported_not_hidden(sim):
    await control("/_control", {"video_polls": 1, "video_fail": True})
    ref = await cr.create_asset("meta", "meta_video", "1001", {"url": "https://povu-demo.test/v/bad.mp4", "title": "POVU bad"})
    st = await cr.poll_asset("meta", "meta_video", "1001", ref, 2, 0)
    assert st["state"] == "FAILED" and st["detail"] == "error"


@pytest.mark.asyncio
async def test_linkedin_sponsored_carousel_post_then_creative_references_it(sim):
    await control("/_control", {"video_polls": 2})
    ref = await cr.create_asset("linkedin", "linkedin_post", "5001", {
        "type": "carousel", "organization_urn": "urn:li:organization:5001", "commentary": "POVU range",
        "cards": [{"image_urn": f"urn:li:image:C{i}", "landing_page": f"https://povu-demo.test/p/{i}", "title": f"Card {i}"} for i in range(2)]})
    assert ref.startswith("urn:li:share:")
    assert (await cr.poll_asset("linkedin", "linkedin_post", "5001", ref, 1, 0))["state"] == "PROCESSING"
    assert (await cr.poll_asset("linkedin", "linkedin_post", "5001", ref, 3, 0))["state"] == "READY"
    post = next(c for c in await calls() if c.get("sponsored_post"))["sponsored_post"]
    assert post["adContext"]["dscAdAccount"] == "urn:li:sponsoredAccount:5001" and post["distribution"]["feedDistribution"] == "NONE"
    assert len(post["content"]["carousel"]["cards"]) == 2
    obj, spec = SPECS[("linkedin", "carousel")]
    assert await build("linkedin", obj, {**spec, "share_urn": ref})


def test_asset_input_checks():
    assert cr.asset_problems("meta_video", {"url": "http://x", "title": ""})
    assert cr.asset_problems("linkedin_post", {"type": "carousel", "organization_urn": "urn:li:organization:1", "commentary": "x", "cards": []})
    assert not cr.asset_problems("linkedin_post", {"type": "video", "organization_urn": "urn:li:organization:1", "commentary": "x", "video_urn": "urn:li:video:C1"})


# ── R-B8 review states ────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("verdict,state", [("DISAPPROVED", "REJECTED"), ("WITH_ISSUES", "WARNING")])
async def test_meta_review_pending_then_final_with_reason(verdict, state, sim):
    await control("/_control", {"review": {"meta": verdict}})
    obj, spec = ("OUTCOME_TRAFFIC", {"page_id": "100200300", "link": "https://povu-demo.test/allclean", "message": "POVU AllClean",
                                     "country": "KE"})
    ids = await build("meta", obj, spec)
    b, a = ads.BUILDERS["meta"], ads.ADAPTERS["meta"]
    x = {"account": "1001", "budget": Decimal("60"), "currency": "KES"}
    seen = []
    for _ in range(3):
        body, _ = await ads.send(a, b.read("AD", ids["AD"], x), safe=True)
        seen.append(b.parse_read("AD", body, x)["review"])
    assert seen[0]["state"] == "PENDING" and seen[1]["state"] == state and seen[2]["state"] == state     # polled to a final state
    assert "Advertising Standards" in seen[1]["reason"] and "unsubstantiated" in seen[1]["reason"].lower()


@pytest.mark.asyncio
async def test_tiktok_review_rejection_secondary_status_and_reason(sim):
    await control("/_control", {"review": {"tiktok": "reject"}})
    obj, spec = SPECS[("tiktok", "carousel_ads")]
    ids = await build("tiktok", obj, spec)
    b, a, x = ads.BUILDERS["tiktok"], ads.ADAPTERS["tiktok"], {"account": "7001", "budget": Decimal("60")}
    first = b.parse_read("AD", (await ads.send(a, b.read("AD", ids["AD"], x), safe=True))[0], x)
    final = b.parse_read("AD", (await ads.send(a, b.read("AD", ids["AD"], x), safe=True))[0], x)
    assert first["review"]["state"] == "PENDING" and "AD_STATUS_AUDIT" in first["status"]
    assert final["review"] == {"state": "REJECTED", "reason": "Ad text contains a prohibited claim"} and "AD_STATUS_AUDIT_DENY" in final["status"]


def test_review_state_parsers_without_a_simulator():
    assert cr.review_state("meta", {"effective_status": "PENDING_REVIEW"})["state"] == "PENDING"
    assert cr.review_state("meta", {"effective_status": "ACTIVE"})["state"] == "OK"
    assert cr.review_state("tiktok", {"secondary_status": "AD_STATUS_DELIVERY_OK"})["state"] == "OK"
    assert cr.review_state("tiktok", {"secondary_status": "AD_STATUS_REAUDIT"})["state"] == "PENDING"
    assert cr.review_of_node("DISAPPROVED", "Provider review REJECTED: bad claim") == {"state": "REJECTED", "reason": "bad claim"}


# ── R-B10 Retry-After on all four providers ───────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("provider,seconds", [("meta", 120), ("google", 45), ("linkedin", 30), ("tiktok", 20)])
async def test_rate_limit_carries_the_documented_wait_for_every_provider(provider, seconds, sim, monkeypatch):
    monkeypatch.setattr(ads, "MAX_TRIES", 1)
    await fault(provider, "rate")
    b = ads.BUILDERS[provider]
    obj, spec = {"meta": ("OUTCOME_TRAFFIC", {"page_id": "1", "link": "https://povu-demo.test/a", "message": "m", "country": "KE"}),
                 "google": ("SEARCH", {}), "linkedin": ("WEBSITE_VISIT", {}), "tiktok": ("TRAFFIC", {})}[provider]
    x = {"account": ACCOUNTS[provider][0], "name": "POVU c (povu-t)", "tag": "povu-t", "objective": obj, "budget": Decimal("60"),
         "currency": ACCOUNTS[provider][1], "spec": spec, "ids": {}}
    with pytest.raises(ads.AdsError) as e:
        await ads.send(ads.ADAPTERS[provider], b.create(ads.LEVELS[provider][0], x), safe=False)
    assert e.value.kind == "RATE_LIMIT" and e.value.retry_after == seconds


def test_endpoint_failure_body_and_header_both_carry_retry_after():
    from fastapi import HTTPException
    from app.api.v1.endpoints.ads import _fail
    with pytest.raises(HTTPException) as e:
        _fail(ads.AdsError("RATE_LIMIT", "Meta: slow down", retry_after=120, http_status=429))
    assert e.value.status_code == 429 and e.value.headers["Retry-After"] == "120" and e.value.detail["retry_after"] == 120


@pytest.mark.parametrize("key", list(SPECS))
def test_every_built_format_spec_passes_the_endpoint_whitelist(key):
    """The API's SPEC_KEYS must accept every field a built format uses (PMax / Demand Gen video were refused there once)."""
    from app.api.v1.endpoints.ads import _clean_spec
    prov, _ = key
    assert set(_clean_spec(prov, SPECS[key][1])) == set(SPECS[key][1])


# ── formats on platform-made objects: Meta Collection, LinkedIn Message ad, TikTok Spark Ads (2026-12-10) ──────────────────

@pytest.mark.asyncio
async def test_meta_collection_links_the_instant_experience_and_its_product_set(sim):
    obj, spec = SPECS[("meta", "collection")]
    ids = await build("meta", obj, spec)
    assert all(ids.values())
    c = next(c for c in await calls() if c.get("provider") == "meta" and c.get("edge") == "adcreatives")
    story = json.loads(c["form"]["object_story_spec"])
    assert story["link_data"]["link"] == "https://fb.com/canvas_doc/1771000000000001" and c["form"]["product_set_id"] == "1881000000000001"


@pytest.mark.asyncio
@pytest.mark.parametrize("change,why", [({"product_set_id": "1881000000000999"}, "does not match"), ({"canvas_id": "1771000000000999"}, "does not exist")])
async def test_meta_collection_with_a_wrong_product_set_or_canvas_is_refused(change, why, sim):
    obj, spec = SPECS[("meta", "collection")]
    with pytest.raises(ads.AdsError) as e:
        await build("meta", obj, {**spec, **change})
    assert why in str(e.value)


@pytest.mark.asyncio
async def test_linkedin_message_ad_is_a_sponsored_messaging_campaign_referencing_the_conversation(sim):
    obj, spec = SPECS[("linkedin", "message_ad")]
    ids = await build("linkedin", obj, spec)
    assert all(ids.values())
    sent = [c for c in await calls() if c.get("provider") == "linkedin"]
    camp = next(c for c in sent if c.get("collection") == "adCampaigns")["json"]
    assert camp["type"] == "SPONSORED_INMAILS" and camp["costType"] == "CPS"
    assert next(c for c in sent if c.get("collection") == "creatives")["json"]["content"]["reference"] == "urn:li:sponsoredConversation:9001"


@pytest.mark.asyncio
async def test_linkedin_message_ad_without_sender_consent_is_refused(sim):
    obj, spec = SPECS[("linkedin", "message_ad")]
    with pytest.raises(ads.AdsError) as e:
        await build("linkedin", obj, {**spec, "conversation_urn": "urn:li:sponsoredConversation:9002"})
    assert "sender permission" in str(e.value)


@pytest.mark.asyncio
async def test_tiktok_spark_code_is_applied_then_the_post_is_promoted(sim):
    obj, spec = SPECS[("tiktok", "spark_ads")]
    with pytest.raises(ads.AdsError):                      # not authorized yet: the simulator refuses the ad
        await build("tiktok", obj, spec, tag="povu-spark0")
    item = await cr.create_asset("tiktok", "tiktok_spark_auth", "7001", {"auth_code": "POVU-SPARK-DEMO-0001"})
    assert item == "7311000000000000001"
    st = await cr.poll_asset("tiktok", "tiktok_spark_auth", "7001", item, 1, 0)
    assert st == {"state": "READY", "detail": None, "identity_id": "povu-creator-identity-1"}
    ids = await build("tiktok", obj, {**spec, "identity_id": st["identity_id"], "tiktok_item_id": item})
    assert all(ids.values())
    c = next(c for c in await calls() if c.get("create") == "ad" and c["json"]["creatives"][0].get("tiktok_item_id"))["json"]["creatives"][0]
    assert c["identity_type"] == "AUTH_CODE" and c["ad_format"] == "SINGLE_VIDEO" and "video_id" not in c
    assert all("POVU-SPARK" not in json.dumps(x) for x in await calls())   # the code is never echoed into the call log


@pytest.mark.asyncio
async def test_tiktok_spark_with_an_unknown_code_is_refused(sim):
    assert cr.asset_problems("tiktok_spark_auth", {"auth_code": "x"})
    with pytest.raises(ads.AdsError) as e:
        await cr.create_asset("tiktok", "tiktok_spark_auth", "7001", {"auth_code": "POVU-SPARK-UNKNOWN-1"})
    assert "auth_code" in str(e.value)
