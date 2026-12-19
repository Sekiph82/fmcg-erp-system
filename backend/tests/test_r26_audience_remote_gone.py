"""Owner decision 2026-12-19: a provider's "the audience does not exist" answer to a delete counts as deleted.
Only those answers qualify; permission, auth, rate-limit and other refusals still stop the delete. No database needed."""
import pytest

from app.services.ads_adapters import AdsError
from app.services.audience_sync_adapters import remote_gone


@pytest.mark.parametrize("provider,err", [
    ("meta", AdsError("VALIDATION", "Meta: Unsupported delete request. Object with ID '120210' does not exist, cannot be loaded due "
                                    "to missing permissions, or does not support this operation", None, 400)),
    ("meta", AdsError("PROVIDER", "Meta: Object does not exist", None, 404)),
    ("linkedin", AdsError("PROVIDER", "LinkedIn: Entity not found", None, 404)),
    ("google", AdsError("VALIDATION", "Google Ads: Resource was not found. (RESOURCE_NOT_FOUND)", None, 400)),
    ("google", AdsError("PROVIDER", "Google Ads: NOT_FOUND", None, 404)),
    ("tiktok", AdsError("VALIDATION", "TikTok: Audience not found (code 40002)", None, 200)),
])
def test_not_found_answers_count_as_gone(provider, err):
    assert remote_gone(provider, err) is True


@pytest.mark.parametrize("provider,err", [
    ("meta", AdsError("PERMISSION", "Meta: (#200) Permissions error", None, 403)),
    ("meta", AdsError("AUTH", "Meta: Error validating access token", None, 401)),
    ("meta", AdsError("RATE_LIMIT", "Meta: User request limit reached", 60, 429)),
    ("linkedin", AdsError("PERMISSION", "LinkedIn: Not enough permissions to access: DELETE /dmpSegments", None, 403)),
    ("google", AdsError("VALIDATION", "Google Ads: unsupported update", None, 400)),
    ("google", AdsError("UNKNOWN", "Google Ads: Internal error encountered.", None, 500)),
    ("tiktok", AdsError("VALIDATION", "TikTok: Invalid audience, file_paths or action (code 40002)", None, 200)),
    ("tiktok", AdsError("PERMISSION", "TikTok: No permission to operate advertiser (code 40001)", None, 200)),
    ("meta", RuntimeError("Meta: Object does not exist")),
])
def test_other_refusals_still_stop_the_delete(provider, err):
    assert remote_gone(provider, err) is False
