"""M56.S04.T001 keyword matcher and message rendering, ported from CampaignCue __tests__/keyword-matcher.test.ts and the
dm-worker rendering cases (MIT, Copyright (c) 2026 Anish Raj), plus Turkish and Swahili cases. No database."""
import uuid
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.services import social_automation_service as sas

M = sas.match_keywords


@pytest.mark.parametrize("raw, want", [
    ("Hello 🔥 World 💪", "Hello World"), ("price!!??", "price"), ("hello   world", "hello world"), ("", ""),
    ("🔥💪😊", ""), ("price123", "price123"),
])
def test_strip_special(raw, want):
    assert sas.strip_special(raw) == want


def test_whole_word_cases():
    assert M("I want the LINK", ["link"]) == "link"
    assert M("give me the Link please", ["LINK"]) and M("LINK", ["link"]) and M("liNk", ["LINK"])
    assert M("I am linking to you", ["link"]) is None
    assert M("LINK please", ["link"]) and M("send me the link", ["link"])
    assert M("I want the price", ["link", "price", "info"]) == "price"
    assert M("link and price", ["link", "price"]) == "link"
    assert M("hello world", ["link", "price"]) is None
    assert M("LINK!!!", ["link"]) == "link"


def test_partial_cases():
    assert M("I am linking to you", ["link"], False) == "link"
    assert M("unbreakable bond", ["break"], False) == "break"
    assert M("LINKING", ["link"], False) == "link"


def test_edge_cases():
    assert M("", ["link"]) is None
    assert M("give me the link", []) is None
    assert M("🔥🔥🔥", ["link"]) is None
    assert M("🔥 LINK 🔥", ["link"]) == "link"
    assert M("send info", ["info!"]) == "info!"
    assert M("I want more info please", ["more info"]) == "more info"


def test_turkish_dotted_and_dotless_i():
    assert M("FİYAT nedir?", ["fiyat"]) == "fiyat"
    assert M("FIYAT nedir", ["fiyat"]) == "fiyat"          # typed without Turkish letters
    assert M("fıyat?", ["FİYAT"]) == "FİYAT"
    assert M("fiyatı ne kadar", ["fiyat"]) is None           # whole word: suffixed form is another word
    assert M("fiyatı ne kadar", ["fiyat"], False) == "fiyat"
    assert M("BİLGİ lütfen 🙏", ["bilgi"]) == "bilgi"
    assert M("İNDİRİM var mı", ["indirim"]) == "indirim"


def test_swahili():
    assert M("Bei gani? 😍", ["bei"]) == "bei"
    assert M("Nataka KUNUNUA sasa", ["kununua"]) == "kununua"
    assert M("beiyake", ["bei"]) is None
    assert M("POVU Safi inapatikana wapi?", ["inapatikana wapi"]) == "inapatikana wapi"


def test_render_merge_tags_and_tracked_link(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_API_URL", "https://api.povu-demo.example.com")
    a = SimpleNamespace(message="Hey {username}! Here is the offer: {link}", link_url="https://shop.povu-demo.example.com/safi",
                        link_slug="abc123")
    lid = uuid.uuid4()
    assert sas.render(a, "povu_fan", lid) == f"Hey povu_fan! Here is the offer: https://api.povu-demo.example.com/api/v1/public/social/r/abc123?d={lid}"
    a.message = "Hey {USERNAME}! Link: https://shop.povu-demo.example.com/safi"
    assert sas.render(a, None, lid).startswith("Hey there! Link: https://api.povu-demo.example.com/api/v1/public/social/r/abc123")
    a.link_url = None
    a.message = "Hi {username} \\1 $0"
    assert sas.render(a, r"x\g<0>", lid) == r"Hi x\g<0> \1 $0"     # user names are text, never regex replacement syntax
