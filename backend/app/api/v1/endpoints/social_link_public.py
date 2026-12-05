"""M56.S04.T001 tracked link of a comment-to-DM reply: GET /public/social/r/{slug}?d={log id} counts the click and redirects to
the automation's https destination. The company comes from the slug (public resolver: social_automations.link_slug)."""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import rate_limit as rl
from app.db.session import get_db
from app.models.social_automation import SocialAutomation, SocialDMLog

router = APIRouter(dependencies=[Depends(rl.limit_dep("social_link", 120))])


@router.get("/{slug}")
async def follow(slug: str, d: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    a = (await db.execute(select(SocialAutomation).where(SocialAutomation.link_slug == slug[:24]))).scalar_one_or_none()
    if a is None or not (a.link_url or "").startswith("https://"):
        raise HTTPException(404, "Link not found")
    await db.execute(update(SocialAutomation).where(SocialAutomation.id == a.id).values(clicks=SocialAutomation.clicks + 1))
    try:
        log_id = uuid.UUID(d) if d else None
    except ValueError:
        log_id = None
    if log_id:
        await db.execute(update(SocialDMLog).where(SocialDMLog.id == log_id, SocialDMLog.automation_id == a.id)
                         .values(clicks=SocialDMLog.clicks + 1))
    await db.commit()
    return RedirectResponse(a.link_url, status_code=302)
