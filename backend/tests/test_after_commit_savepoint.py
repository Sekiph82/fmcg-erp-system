"""After-commit side effects (CONNECT partner events, web push, poster cleanup) wait for the real commit: releasing a savepoint
(begin_nested) must not fire them early (M54 gate: an invoice issued inside a savepoint was described before it was committed)."""
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.services import connect_partner_events, m51_storage, web_push_service

KEYS = ("connect_partner", "web_push", m51_storage._POSTER_KEY)


def test_savepoint_release_keeps_pending_side_effects():
    connect_partner_events.install_hook()
    web_push_service.install_notification_hook()
    with Session(create_engine("sqlite://")) as s:
        s.execute(text("select 1"))
        for k in KEYS:
            s.info[k] = ["not-a-poster-key"] if k != m51_storage._POSTER_KEY else {"not-a-poster-key"}
        with s.begin_nested():
            pass
        assert all(k in s.info for k in KEYS)
        s.commit()
        assert not any(k in s.info for k in KEYS)
