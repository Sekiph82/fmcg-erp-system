"""M57.S01.T004 (audit D6/X1): one-click approval of legacy AI formulations is frozen; rows stay as archived R&D candidates.

No database needed: the approve route refuses before touching one. Formula approval moves to FormuLab (contract v1 formula_release)."""
import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.api.v1.endpoints import ai


@pytest.mark.asyncio
async def test_approve_is_gone_for_everyone_even_a_superuser():
    from app.core.deps import get_current_user
    from app.main import app
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=uuid.uuid4(), is_superuser=True, is_active=True, roles=[], access_scopes=[], username="povu-rd", email="rd@povu-demo.test")
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.post(f"/api/v1/ai/formulations/{uuid.uuid4()}/approve/")
        assert r.status_code == 410, r.text
        assert "LEGACY_FORMULATION_APPROVAL_FROZEN" in r.text and "FormuLab" in r.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_rows_are_labelled_archived_rd_candidates():
    row = SimpleNamespace(id=uuid.uuid4(), name="POVU lavender floor cleaner draft", product_category="floor_cleaner", version="1",
                          target_properties={}, cost_target=None, performance_priority="balanced", formulation_data={"ingredients": []},
                          estimated_cost_per_kg=None, is_approved=True, is_favorite=False, notes=None, created_at="2026-11-30")
    d = ai._form_to_dict(row)
    assert d["legacy"] is True and d["status"] == "ARCHIVED_RD_CANDIDATE" and d["is_approved"] is True   # history kept, not hidden


def test_the_page_has_no_approve_control():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "frontend/src/app/dashboard/ai/formulations/page.tsx").read_text(encoding="utf-8")
    assert "approveFormulation" not in src and "legacy-formulation-notice" in src
