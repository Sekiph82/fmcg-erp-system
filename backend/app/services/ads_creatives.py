"""Ad creative formats, async creative assets and provider review states (M52 remediation R-B7..R-B9).

Everything here is request shaping and parsing; calls go through `ads_adapters.send` (provider_client egress only) and
the campaign gate / approval / cap flow in `ads_service` is unchanged: a new format is just another spec of the same
paused-draft tree, so two-person approval and spend caps apply to every format.

Official references (field names as documented; UNVERIFIED = the page could not be read here, a reviewer must confirm):
 Meta Marketing API  https://developers.facebook.com/docs/marketing-api/reference/ad-creative-object-story-spec/
   link_data.child_attachments (carousel, 2-10 cards: link, picture, name, call_to_action), video_data (video_id, image_url,
   title, message, call_to_action). Video upload https://developers.facebook.com/docs/graph-api/reference/ad-account/advideos/
   (POST act_<id>/advideos file_url -> id; GET <video>?fields=status -> status.video_status processing|ready|error).
   Review: ad effective_status PENDING_REVIEW|IN_PROCESS|DISAPPROVED|WITH_ISSUES, fields ad_review_feedback / issues_info
   https://developers.facebook.com/docs/marketing-api/reference/adgroup/
 Google Ads API  https://developers.google.com/google-ads/api/reference/rpc/latest/AdGroupAd
   responsive_display_ad (marketing_images, square_marketing_images, headlines, long_headline, descriptions, business_name),
   demand_gen_carousel_ad (business_name, logo_image, headline, description, call_to_action_text, carousel_cards).
   Images are existing Asset resource names (customers/<id>/assets/<id>): asset upload is not built (disabled below).
   UNVERIFIED: AdGroupType DEMAND_GEN_ADS and Campaign.target_spend (maximize clicks) for Demand Gen campaigns.
 LinkedIn Marketing API (Linkedin-Version header)
   https://learn.microsoft.com/en-us/linkedin/marketing/integrations/ads/advertising-targeting/version/carousel-ads-integrations
   a carousel / video ad is a creative that references a sponsored Post: the Post (Posts API, content.carousel.cards or
   content.media, adContext.dscAdAccount) is created first (asset kind linkedin_post), then the creative content.reference.
 TikTok API for Business v1.3  https://business-api.tiktok.com/portal/docs
   ad/create creatives[].ad_format CAROUSEL_ADS (image_ids 2-35, music_id required: https://ads.tiktok.com/help/article/specifications-for-carousel-ads),
   file/video/ad/upload (UPLOAD_BY_URL) + file/video/ad/info, file/image/ad/upload; ad secondary_status AD_STATUS_AUDIT*,
   AD_STATUS_AUDIT_DENY. UNVERIFIED: the field that carries the rejection text (reject_reason / reject_info), image_ids / music_id
   parameter spelling, and whether video/ad/info exposes a processing status (absence of the video = still processing).
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Optional
from urllib.parse import quote

from app.core.config import settings
from app.services.ads_adapters import ADAPTERS, AdsError, Req, _dec, _https, send


def _fmt(label: str, ref: str, reason: Optional[str] = None) -> dict:
    return {"label": label, "official": ref, "built": reason is None, "reason": reason}


# built=False entries are shown as a disabled option with the official reason (never a silent gap).
FORMATS: dict[str, dict[str, dict]] = {
    "meta": {
        "link": _fmt("Link ad (single image link)", "object_story_spec.link_data"),
        "carousel": _fmt("Carousel (2-10 cards)", "object_story_spec.link_data.child_attachments"),
        "video": _fmt("Video ad", "object_story_spec.video_data"),
        "collection": _fmt("Collection (Instant Experience + product set)", "object_story_spec.link_data.link "
                           "https://fb.com/canvas_doc/<canvas_id> + AdCreative.product_set_id (existing Instant Experience)"),
    },
    "google": {
        "rsa": _fmt("Responsive search ad", "AdGroupAd.ad.responsive_search_ad"),
        "rda": _fmt("Responsive display ad", "AdGroupAd.ad.responsive_display_ad"),
        "demand_gen_carousel": _fmt("Demand Gen carousel ad", "AdGroupAd.ad.demand_gen_carousel_ad"),
        "pmax": _fmt("Performance Max (asset group)", "AssetGroup + AssetGroupAsset (one atomic googleAds:mutate)"),
        "demand_gen_video": _fmt("Demand Gen video ad", "AdGroupAd.ad.demand_gen_video_responsive_ad (YouTube video asset)"),
    },
    "linkedin": {
        "existing_post": _fmt("Existing post (single image / text)", "creatives content.reference"),
        "carousel": _fmt("Carousel (CAROUSEL)", "Posts API content.carousel.cards + creative content.reference"),
        "single_video": _fmt("Single video (SINGLE_VIDEO)", "Posts API content.media (urn:li:video) + creative content.reference"),
        "message_ad": _fmt("Message ad (Sponsored Messaging)", "adCampaigns type SPONSORED_INMAILS + creatives content.reference "
                           "urn:li:sponsoredConversation (existing conversation whose sender consented)"),
    },
    "tiktok": {
        "single_video": _fmt("Single video (SINGLE_VIDEO)", "ad/create creatives.ad_format"),
        "carousel_ads": _fmt("Carousel (CAROUSEL_ADS)", "ad/create creatives.ad_format CAROUSEL_ADS"),
        "spark_ads": _fmt("Spark Ads (authorized TikTok post)", "tt_video/authorize (creator's auth code) + ad/create identity_type "
                          "AUTH_CODE, tiktok_item_id"),
    },
}
DEFAULT_FORMAT = {"meta": "link", "google": "rsa", "linkedin": "existing_post", "tiktok": "single_video"}
GOOGLE_OBJECTIVE = {"rsa": "SEARCH", "rda": "DISPLAY", "demand_gen_carousel": "DEMAND_GEN", "demand_gen_video": "DEMAND_GEN",
                    "pmax": "PERFORMANCE_MAX"}
ASSET_RE = re.compile(r"^customers/\d+/assets/\d+$")


def format_of(provider: str, spec: dict) -> str:
    return str(spec.get("format") or DEFAULT_FORMAT[provider])


def catalogue(provider: str) -> list[dict]:
    return [{"key": k, **v, "default": k == DEFAULT_FORMAT[provider]} for k, v in FORMATS[provider].items()]


def _lst(spec: dict, k: str) -> list:
    v = spec.get(k)
    return v if isinstance(v, list) else ([v] if v else [])


def _all_https(vals: list) -> bool:
    return all(_https(v) for v in vals)


def format_problems(provider: str, objective: str, spec: dict) -> list[str]:
    """Local checks of documented limits for the chosen creative format (the only check where no validate-only exists)."""
    fmt = format_of(provider, spec)
    entry = FORMATS[provider].get(fmt)
    if entry is None:
        return [f"{provider} has no creative format {fmt!r}."]
    if not entry["built"]:
        return [f"{entry['label']} is not available: {entry['reason']}"]
    p: list[str] = []
    if provider == "meta":
        if not str(spec.get("page_id", "")).isdigit():
            p.append("Meta needs the Facebook Page id the ad runs from.")
        if fmt != "collection" and not _https(spec.get("link")):     # a collection links to its Instant Experience
            p.append("Meta link must be an https URL.")
        if not str(spec.get("message") or "").strip():
            p.append("Meta ad text (message) is required.")
        if not re.fullmatch(r"[A-Za-z]{2}", str(spec.get("country", ""))):
            p.append("Meta targeting needs a 2-letter country code.")
        if fmt == "carousel":
            links, pics, names = _lst(spec, "card_links"), _lst(spec, "card_images"), _lst(spec, "card_titles")
            if not 2 <= len(links) <= 10:
                p.append("A Meta carousel needs 2-10 cards.")
            if not (len(links) == len(pics) == len(names)) or not _all_https(links) or not _all_https(pics) \
                    or any(not str(t).strip() for t in names):
                p.append("Every carousel card needs an https link, an https picture and a title (same count in each list).")
        elif fmt == "collection":
            if not str(spec.get("canvas_id", "")).isdigit():
                p.append("A Meta collection needs the id of an existing Instant Experience (canvas_id, built in Meta Ads Manager).")
            if not str(spec.get("product_set_id", "")).isdigit():
                p.append("A Meta collection needs the product set id (product_set_id) of the catalog the Instant Experience shows.")
        elif fmt == "video":
            if not str(spec.get("video_id", "")).isdigit():
                p.append("A Meta video ad needs the video_id of an uploaded video (upload it first and wait until it is ready).")
            if not _https(spec.get("thumbnail_url")):
                p.append("A Meta video ad needs an https thumbnail image (image_url).")
    elif provider == "google":
        want = GOOGLE_OBJECTIVE[fmt]
        if objective != want:
            p.append(f"The {entry['label']} format belongs to the {want} objective (got {objective}).")
        hs, ds = _lst(spec, "headlines"), _lst(spec, "descriptions")
        if not _https(spec.get("final_url")):
            p.append("Google final URL must be an https URL.")
        if fmt == "rsa":
            if not 3 <= len(hs) <= 15 or any(not h or len(h) > 30 for h in hs):
                p.append("Responsive search ads need 3–15 headlines of at most 30 characters.")
            if not 2 <= len(ds) <= 4 or any(not d or len(d) > 90 for d in ds):
                p.append("Responsive search ads need 2–4 descriptions of at most 90 characters.")
        if fmt in ("rsa", "rda") and _dec(spec.get("cpc_bid")) <= 0:
            p.append("Google manual CPC bid must be positive.")
        if fmt == "rda":
            if not 1 <= len(hs) <= 5 or any(not h or len(h) > 30 for h in hs):
                p.append("Responsive display ads need 1–5 headlines of at most 30 characters.")
            if not str(spec.get("long_headline") or "").strip() or len(str(spec.get("long_headline"))) > 90:
                p.append("Responsive display ads need a long headline of at most 90 characters.")
            if not 1 <= len(ds) <= 5 or any(not d or len(d) > 90 for d in ds):
                p.append("Responsive display ads need 1–5 descriptions of at most 90 characters.")
            if not 0 < len(str(spec.get("business_name") or "")) <= 25:
                p.append("Responsive display ads need a business name of at most 25 characters.")
            for k, label in (("marketing_image_assets", "landscape (1.91:1) image"), ("square_image_assets", "square image")):
                v = _lst(spec, k)
                if not v or any(not ASSET_RE.match(str(a)) for a in v):
                    p.append(f"Responsive display ads need at least one {label} asset (customers/<id>/assets/<id>).")
        if fmt == "demand_gen_carousel":
            cards = _lst(spec, "carousel_card_assets")
            if not 2 <= len(cards) <= 10 or any(not ASSET_RE.match(str(a)) for a in cards):
                p.append("A Demand Gen carousel needs 2–10 carousel card assets (customers/<id>/assets/<id>).")
            if not ASSET_RE.match(str(spec.get("logo_asset") or "")):
                p.append("A Demand Gen carousel needs a logo image asset (customers/<id>/assets/<id>).")
            if not 0 < len(str(spec.get("business_name") or "")) <= 25:
                p.append("A Demand Gen carousel needs a business name of at most 25 characters.")
            if not 0 < len(str(spec.get("headline") or "")) <= 40:
                p.append("A Demand Gen carousel needs a headline of at most 40 characters.")
            if not 0 < len(str(spec.get("description") or "")) <= 90:
                p.append("A Demand Gen carousel needs a description of at most 90 characters.")
            if not 0 < len(str(spec.get("cta_text") or "")) <= 30:
                p.append("A Demand Gen carousel needs call-to-action text of at most 30 characters.")
        if fmt in ("pmax", "demand_gen_video"):
            hmax, lbl = (30, "Performance Max") if fmt == "pmax" else (40, "A Demand Gen video ad")
            lh = _lst(spec, "long_headlines")
            if not (3 if fmt == "pmax" else 1) <= len(hs) <= (15 if fmt == "pmax" else 5) or any(not h or len(h) > hmax for h in hs):
                p.append(f"{lbl} needs {'3–15' if fmt == 'pmax' else '1–5'} headlines of at most {hmax} characters.")
            if not 1 <= len(lh) <= 5 or any(not h or len(h) > 90 for h in lh):
                p.append(f"{lbl} needs 1–5 long headlines of at most 90 characters.")
            if not (2 if fmt == "pmax" else 1) <= len(ds) <= 5 or any(not d or len(d) > 90 for d in ds):
                p.append(f"{lbl} needs {'2–5' if fmt == 'pmax' else '1–5'} descriptions of at most 90 characters.")
            if not 0 < len(str(spec.get("business_name") or "")) <= 25:
                p.append(f"{lbl} needs a business name of at most 25 characters.")
            need = ((("marketing_image_assets", "landscape image"), ("square_image_assets", "square image"), ("logo_assets", "logo"))
                    if fmt == "pmax" else (("video_assets", "YouTube video"), ("logo_assets", "logo")))
            for k, label in need:
                v = _lst(spec, k)
                if not v or len(v) > 5 or any(not ASSET_RE.match(str(a)) for a in v):
                    p.append(f"{lbl} needs 1–5 {label} assets (customers/<id>/assets/<id>).")
    elif provider == "linkedin":
        if fmt == "message_ad":
            if not re.fullmatch(r"urn:li:sponsoredConversation:\d+", str(spec.get("conversation_urn", ""))):
                p.append("A LinkedIn message ad needs an existing sponsored conversation (urn:li:sponsoredConversation:…) whose "
                         "sender member has granted sender permission.")
        elif not re.fullmatch(r"urn:li:(share|ugcPost):\d+", str(spec.get("share_urn", ""))):
            p.append("LinkedIn creative needs an existing post URN (urn:li:share:… or urn:li:ugcPost:…); for a carousel or video "
                     "create the sponsored post first (asset linkedin_post).")
        if not re.fullmatch(r"urn:li:geo:\d+", str(spec.get("geo_urn", ""))):
            p.append("LinkedIn targeting needs a location URN (urn:li:geo:…).")
        if _dec(spec.get("unit_cost")) <= 0:
            p.append("LinkedIn bid (unit cost) must be positive.")
    elif provider == "tiktok":
        locs = _lst(spec, "location_ids")
        if not locs or any(not str(x).isdigit() for x in locs):
            p.append("TikTok ad group needs location ids.")
        if not str(spec.get("identity_id") or "").strip():
            p.append("TikTok ads need an identity_id (asset prerequisite).")
        if fmt == "single_video" and not str(spec.get("video_id") or "").strip():
            p.append("TikTok ads need an uploaded video_id (upload it first and wait until it is ready).")
        if fmt == "carousel_ads":
            imgs = _lst(spec, "image_ids")
            if not 2 <= len(imgs) <= 35:
                p.append("A TikTok carousel needs 2-35 uploaded image_ids.")
            if not str(spec.get("music_id") or "").strip():
                p.append("A TikTok carousel needs a music_id (music is required for carousel ads).")
        if fmt == "spark_ads" and not str(spec.get("tiktok_item_id") or "").isdigit():
            p.append("Spark Ads need the post's tiktok_item_id: apply the creator's authorization code first (asset Spark post).")
        if fmt != "spark_ads" and (not str(spec.get("ad_text") or "").strip() or len(str(spec.get("ad_text") or "")) > 100):   # Spark uses the post's caption
            p.append("TikTok ad text is required (at most 100 characters).")
        if not _https(spec.get("landing_page_url")):
            p.append("TikTok landing page must be an https URL.")
    return p


# ── builders (called by ads_adapters builders for the non-default formats) ───────────────────────────

def meta_story_spec(s: dict) -> dict:
    fmt, page = format_of("meta", s), str(s.get("page_id"))
    cta = {"type": "LEARN_MORE", "value": {"link": s.get("link")}}
    if fmt == "carousel":
        cards = [{"link": l, "picture": pic, "name": n, "call_to_action": {"type": "LEARN_MORE", "value": {"link": l}}}
                 for l, pic, n in zip(_lst(s, "card_links"), _lst(s, "card_images"), _lst(s, "card_titles"))]
        return {"page_id": page, "link_data": {"link": s.get("link"), "message": s.get("message"), "child_attachments": cards,
                                               "multi_share_end_card": False}}
    if fmt == "collection":    # UNVERIFIED live: Instant Experience URL form and creative-level product_set_id
        return {"page_id": page, "link_data": {"link": f"https://fb.com/canvas_doc/{s.get('canvas_id')}", "message": s.get("message"),
                                               "name": s.get("headline") or "", "call_to_action": {"type": "LEARN_MORE"}}}
    if fmt == "video":
        return {"page_id": page, "video_data": {"video_id": str(s.get("video_id")), "image_url": s.get("thumbnail_url"),
                                                "title": s.get("headline") or "", "message": s.get("message"), "call_to_action": cta}}
    return {"page_id": page, "link_data": {"link": s.get("link"), "message": s.get("message"), "name": s.get("headline") or ""}}


def google_campaign_extra(x: dict) -> dict:
    """Channel-specific campaign fields for the non-search formats."""
    obj = x["objective"]
    if obj == "DISPLAY":
        return {"advertisingChannelType": "DISPLAY", "manualCpc": {}, "networkSettings": {"targetContentNetwork": True}}
    if obj == "DEMAND_GEN":
        return {"advertisingChannelType": "DEMAND_GEN", "targetSpend": {}}      # UNVERIFIED: maximize-clicks field name
    if obj == "PERFORMANCE_MAX":     # UNVERIFIED live: brandGuidelinesEnabled off keeps business name/logo in the asset group
        return {"advertisingChannelType": "PERFORMANCE_MAX", "maximizeConversions": {}, "brandGuidelinesEnabled": False}
    return {}


def google_adgroup(x: dict, micros) -> dict:
    s = x["spec"]
    if x["objective"] == "DISPLAY":
        return {"type": "DISPLAY_STANDARD", "cpcBidMicros": micros(s.get("cpc_bid"))}
    return {"type": "DEMAND_GEN_ADS"}                                         # UNVERIFIED enum name


def google_ad(x: dict) -> dict:
    s, fmt = x["spec"], format_of("google", x["spec"])
    if fmt == "rda":
        return {"finalUrls": [s.get("final_url")], "responsiveDisplayAd": {
            "marketingImages": [{"asset": a} for a in _lst(s, "marketing_image_assets")],
            "squareMarketingImages": [{"asset": a} for a in _lst(s, "square_image_assets")],
            "headlines": [{"text": h} for h in _lst(s, "headlines")], "longHeadline": {"text": s.get("long_headline")},
            "descriptions": [{"text": d} for d in _lst(s, "descriptions")], "businessName": s.get("business_name")}}
    if fmt == "demand_gen_video":
        return {"finalUrls": [s.get("final_url")], "demandGenVideoResponsiveAd": {
            "headlines": [{"text": h} for h in _lst(s, "headlines")], "longHeadlines": [{"text": h} for h in _lst(s, "long_headlines")],
            "descriptions": [{"text": d} for d in _lst(s, "descriptions")], "videos": [{"asset": a} for a in _lst(s, "video_assets")],
            "logoImages": [{"asset": a} for a in _lst(s, "logo_assets")], "businessName": {"text": s.get("business_name")}}}
    return {"finalUrls": [s.get("final_url")], "demandGenCarouselAd": {
        "businessName": s.get("business_name"), "logoImage": {"asset": s.get("logo_asset")}, "headline": s.get("headline"),
        "description": s.get("description"), "callToActionText": s.get("cta_text"),
        "carouselCards": [{"asset": a} for a in _lst(s, "carousel_card_assets")]}}


def google_pmax_ops(x: dict, cid: str, campaign: str, first: int) -> list[dict]:
    """Performance Max asset group: Google accepts an asset group only together with its minimum assets, so the text
    assets (temporary ids -first, -first-1, …), the asset group and every asset link go in ONE googleAds:mutate (atomic).
    Image assets are existing resource names (customers/<id>/assets/<id>)."""
    s, n, ops, links = x["spec"], first, [], []
    group = f"customers/{cid}/assetGroups/-{n}"
    n += 1
    texts = ([("HEADLINE", t) for t in _lst(s, "headlines")] + [("LONG_HEADLINE", t) for t in _lst(s, "long_headlines")]
             + [("DESCRIPTION", t) for t in _lst(s, "descriptions")] + [("BUSINESS_NAME", s.get("business_name"))])
    for ft, t in texts:
        rn = f"customers/{cid}/assets/-{n}"
        n += 1
        ops.append({"assetOperation": {"create": {"resourceName": rn, "textAsset": {"text": t}}}})
        links.append((ft, rn))
    links += ([("MARKETING_IMAGE", a) for a in _lst(s, "marketing_image_assets")]
              + [("SQUARE_MARKETING_IMAGE", a) for a in _lst(s, "square_image_assets")] + [("LOGO", a) for a in _lst(s, "logo_assets")])
    ops.append({"assetGroupOperation": {"create": {"resourceName": group, "name": x["name"], "campaign": campaign,
                                                   "finalUrls": [s.get("final_url")], "status": "PAUSED"}}})
    ops += [{"assetGroupAssetOperation": {"create": {"assetGroup": group, "asset": a, "fieldType": ft}}} for ft, a in links]
    return ops


def tiktok_creative(x: dict) -> dict:
    s, fmt = x["spec"], format_of("tiktok", x["spec"])
    base = {"ad_name": x["name"], "identity_type": "CUSTOMIZED_USER", "identity_id": s.get("identity_id"),
            "ad_text": s.get("ad_text"), "call_to_action": "LEARN_MORE", "landing_page_url": s.get("landing_page_url")}
    if fmt == "spark_ads":     # UNVERIFIED live: identity_type AUTH_CODE with the identity returned by tt_video/info
        return {"ad_name": x["name"], "identity_type": "AUTH_CODE", "identity_id": s.get("identity_id"), "ad_format": "SINGLE_VIDEO",
                "tiktok_item_id": str(s.get("tiktok_item_id")), "call_to_action": "LEARN_MORE", "landing_page_url": s.get("landing_page_url")}
    if fmt == "carousel_ads":
        return {**base, "ad_format": "CAROUSEL_ADS", "image_ids": [str(i) for i in _lst(s, "image_ids")], "music_id": s.get("music_id")}
    return {**base, "ad_format": "SINGLE_VIDEO", "video_id": s.get("video_id")}


# ── provider review state (R-B8) ─────────────────────────────────────────────────────────────────

META_PENDING = {"PENDING_REVIEW", "IN_PROCESS", "PENDING_BILLING_INFO"}
TT_REASON_FIELDS = ("reject_reason", "reject_info", "audit_reject_reason")      # UNVERIFIED spelling: first one present wins


def review_state(provider: str, body: dict) -> Optional[dict]:
    """{"state": PENDING | REJECTED | WARNING | OK, "reason": str | None} for an AD object; None for other levels."""
    if provider == "meta":
        eff = str(body.get("effective_status") or "").upper()
        fb = (body.get("ad_review_feedback") or {})
        parts = [str(v) for g in ("global", "placement_specific") for v in ((fb.get(g) or {}).values()
                 if isinstance(fb.get(g), dict) else [])]
        parts += [str(i.get("error_summary") or i.get("error_message")) for i in body.get("issues_info") or [] if isinstance(i, dict)]
        reason = "; ".join(x for x in parts if x and x != "None")[:400] or None
        if eff == "DISAPPROVED":
            return {"state": "REJECTED", "reason": reason or "Meta disapproved the ad (no reason returned)."}
        if eff == "WITH_ISSUES":
            return {"state": "WARNING", "reason": reason or "Meta reports issues with the ad (no reason returned)."}
        return {"state": "PENDING" if eff in META_PENDING else "OK", "reason": None}
    if provider == "tiktok":
        sec = str(body.get("secondary_status") or "").upper()
        reason = next((str(body[k]) for k in TT_REASON_FIELDS if body.get(k)), None)
        if "DENY" in sec or "REJECT" in sec:
            return {"state": "REJECTED", "reason": (reason or "TikTok rejected the ad (no reason returned).")[:400]}
        return {"state": "PENDING" if "AUDIT" in sec else "OK", "reason": None}
    return None


def review_of_node(provider_status: Optional[str], last_error: Optional[str]) -> Optional[dict]:
    if last_error and last_error.startswith("Provider review "):
        state, _, reason = last_error[len("Provider review "):].partition(": ")
        return {"state": state, "reason": reason}
    return None


# ── async creative assets (R-B9) ─────────────────────────────────────────────────────────────────

ASSET_KINDS = {"meta_video": "meta", "tiktok_video": "tiktok", "tiktok_image": "tiktok", "linkedin_post": "linkedin",
               "google_youtube_video": "google", "tiktok_spark_auth": "tiktok"}


def asset_problems(kind: str, p: dict) -> list[str]:
    out: list[str] = []
    if kind in ("meta_video", "tiktok_video") and not _https(p.get("url")):
        out.append("The video must be a public https URL.")
    if kind == "tiktok_image" and not _https(p.get("url")):
        out.append("The image must be a public https URL.")
    if kind == "google_youtube_video" and not re.fullmatch(r"[A-Za-z0-9_-]{11}", str(p.get("youtube_video_id", ""))):
        out.append("Give the 11-character id of a YouTube video on the linked channel.")
    if kind in ("meta_video", "tiktok_video", "tiktok_image", "google_youtube_video") and not 1 <= len(str(p.get("title") or "")) <= 100:
        out.append("Give the asset a title of 1-100 characters.")
    if kind == "tiktok_spark_auth" and not re.fullmatch(r"[\w#+/=.-]{6,200}", str(p.get("auth_code", ""))):
        out.append("Paste the authorization code the post's creator generated in TikTok (Ad settings > Ad authorization).")
    if kind == "linkedin_post":
        if not re.fullmatch(r"urn:li:organization:\d+", str(p.get("organization_urn", ""))):
            out.append("LinkedIn needs the organization URN (urn:li:organization:…) the post is authored by.")
        if not 1 <= len(str(p.get("commentary") or "")) <= 600:
            out.append("The sponsored post needs introductory text of 1-600 characters.")
        if p.get("type") == "carousel":
            cards = p.get("cards") or []
            if not 2 <= len(cards) <= 10 or any(not re.fullmatch(r"urn:li:image:[\w-]+", str(c.get("image_urn", "")))
                                                or not _https(c.get("landing_page")) for c in cards):
                out.append("A LinkedIn carousel needs 2-10 cards, each with an uploaded image URN (urn:li:image:…) and an https landing page.")
        elif p.get("type") == "video":
            if not re.fullmatch(r"urn:li:video:[\w-]+", str(p.get("video_urn", ""))):
                out.append("A LinkedIn video ad post needs an uploaded video URN (urn:li:video:…).")
        else:
            out.append("type must be carousel or video.")
    return out


def _li_base() -> str:
    return f"{settings.LINKEDIN_ADS_API_URL.rstrip('/')}/rest"


def _tt(path: str) -> str:
    return f"{settings.TIKTOK_ADS_API_URL.rstrip('/')}/open_api/v1.3/{path}"


def asset_create_req(kind: str, account: str, p: dict) -> Req:
    if kind == "google_youtube_video":     # links an existing YouTube video as an asset (no upload through the Ads API)
        return Req("POST", ADAPTERS["google"]._url(f"customers/{account.replace('-', '')}/assets:mutate"), json={"operations": [
            {"create": {"name": p["title"], "type": "YOUTUBE_VIDEO", "youtubeVideoAsset": {"youtubeVideoId": p["youtube_video_id"]}}}]})
    if kind == "meta_video":
        return Req("POST", ADAPTERS["meta"]._url(f"act_{account}/advideos"), data={"file_url": p["url"], "title": p["title"]})
    if kind == "tiktok_video":
        return Req("POST", _tt("file/video/ad/upload/"), json={"advertiser_id": account, "upload_type": "UPLOAD_BY_URL",
                                                               "video_url": p["url"], "file_name": p["title"]})
    if kind == "tiktok_image":
        return Req("POST", _tt("file/image/ad/upload/"), json={"advertiser_id": account, "upload_type": "UPLOAD_BY_URL",
                                                               "image_url": p["url"], "file_name": p["title"]})
    body = {"author": p["organization_urn"], "commentary": p["commentary"], "visibility": "PUBLIC", "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
            "distribution": {"feedDistribution": "NONE", "targetEntities": [], "thirdPartyDistributionChannels": []},
            "adContext": {"dscAdAccount": f"urn:li:sponsoredAccount:{account}", "dscStatus": "ACTIVE",
                          **({"dscAdType": "VIDEO"} if p["type"] == "video" else {})}}
    if p["type"] == "carousel":
        body["content"] = {"carousel": {"cards": [{"media": {"id": c["image_urn"], "title": str(c.get("title") or "")[:100]},
                                                   "landingPage": c["landing_page"]} for c in p["cards"]]}}
    else:
        body["content"] = {"media": {"id": p["video_urn"], "title": str(p.get("title") or "POVU video")[:100]}}
    return Req("POST", f"{_li_base()}/posts", json=body)


def asset_ref(kind: str, body, headers) -> str:
    if kind == "meta_video":
        ref = (body or {}).get("id")
    elif kind == "google_youtube_video":
        ref = ((body or {}).get("results") or [{}])[0].get("resourceName")
    elif kind in ("tiktok_video", "tiktok_image"):
        row = body[0] if isinstance(body, list) and body else (body or {})
        ref = row.get("video_id" if kind == "tiktok_video" else "image_id")
    else:
        ref = headers.get("x-restli-id")
    if not ref:
        raise AdsError("UNKNOWN", f"{kind}: the provider did not return an id; check the platform before uploading again.")
    return str(ref)


def asset_status_req(kind: str, account: str, ref: str) -> Req:
    if kind == "google_youtube_video":
        return Req("POST", ADAPTERS["google"]._url(f"customers/{account.replace('-', '')}/googleAds:search"),
                   json={"query": f"SELECT asset.resource_name, asset.type FROM asset WHERE asset.resource_name = '{ref}'"})
    if kind == "meta_video":
        return Req("GET", ADAPTERS["meta"]._url(ref), params={"fields": "status"})
    if kind == "tiktok_spark_auth":    # the authorized posts of the advertiser; ref is the post's item id
        return Req("GET", _tt("tt_video/list/"), params={"advertiser_id": account})
    if kind == "tiktok_video":
        return Req("GET", _tt("file/video/ad/info/"), params={"advertiser_id": account, "video_ids": json.dumps([ref])})
    if kind == "tiktok_image":
        return Req("GET", _tt("file/image/ad/info/"), params={"advertiser_id": account, "image_ids": json.dumps([ref])})
    return Req("GET", f"{_li_base()}/posts/{quote(ref, safe='')}")


def asset_state(kind: str, body: dict) -> dict:
    """{"state": READY | PROCESSING | FAILED, "detail": str | None}"""
    if kind == "meta_video":
        vs = ((body.get("status") or {}).get("video_status") or "").lower()
        return {"state": {"ready": "READY", "error": "FAILED"}.get(vs, "PROCESSING"), "detail": vs or None}
    if kind in ("tiktok_video", "tiktok_image"):
        return {"state": "READY" if (body or {}).get("list") else "PROCESSING", "detail": None}
    if kind == "google_youtube_video":
        return {"state": "READY" if (body or {}).get("results") else "FAILED", "detail": None}
    if kind == "tiktok_spark_auth":
        return {"state": "PROCESSING", "detail": None}     # resolved by poll_asset, which knows the item id
    lc = str(body.get("lifecycleState") or "")
    return {"state": {"PUBLISHED": "READY", "PUBLISH_FAILED": "FAILED"}.get(lc, "PROCESSING"), "detail": lc or None}


async def create_asset(provider: str, kind: str, account: str, p: dict) -> str:
    if kind == "tiktok_spark_auth":
        # Spark Ads: apply the creator's code to the advertiser, then read which post it unlocked. The code itself is not kept:
        # the reference is the post's item id. UNVERIFIED live: tt_video/info field names item_info.item_id / user_info.identity_id.
        await send(ADAPTERS["tiktok"], Req("POST", _tt("tt_video/authorize/"), json={"advertiser_id": account, "auth_code": p["auth_code"]}), safe=False)
        info, _ = await send(ADAPTERS["tiktok"], Req("GET", _tt("tt_video/info/"), params={"advertiser_id": account, "auth_code": p["auth_code"]}), safe=True)
        item = str(((info or {}).get("item_info") or {}).get("item_id") or "")
        if not item.isdigit():
            raise AdsError("PROVIDER", "TikTok did not say which post the authorization code unlocks.")
        return item
    out, headers = await send(ADAPTERS[provider], asset_create_req(kind, account, p), safe=False)
    return asset_ref(kind, out, headers)


async def poll_asset(provider: str, kind: str, account: str, ref: str, tries: int, delay: float) -> dict:
    """Poll until READY / FAILED or the tries run out (then PROCESSING: the caller asks again later)."""
    st = {"state": "PROCESSING", "detail": None}
    for i in range(max(1, tries)):
        out, _ = await send(ADAPTERS[provider], asset_status_req(kind, account, ref), safe=True)
        st = asset_state(kind, out)
        if kind == "tiktok_spark_auth":
            row = next((r for r in (out or {}).get("list") or [] if str((r.get("item_info") or {}).get("item_id")) == ref), None)
            st = ({"state": "READY", "detail": None, "identity_id": (row.get("user_info") or {}).get("identity_id")} if row
                  else {"state": "FAILED", "detail": "the authorization is not (or no longer) listed for this advertiser"})
        if st["state"] != "PROCESSING":
            break
        if i < tries - 1 and delay:
            await asyncio.sleep(delay)
    return st
