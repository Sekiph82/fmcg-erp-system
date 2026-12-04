"""After-commit side effects (CONNECT partner events, web push, poster cleanup) wait for the real commit: releasing a savepoint
(begin_nested) must not fire them early (M54 gate: an invoice issued inside a savepoint was described before it was committed), and
a rolled-back savepoint drops only the events collected inside it, never the outer transaction's (M54 review)."""
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.services import connect_partner_events, m51_storage, web_push_service

TAGGED = ("connect_partner", "web_push")


def test_savepoint_release_keeps_pending_side_effects():
    connect_partner_events.install_hook()
    web_push_service.install_notification_hook()
    with Session(create_engine("sqlite://")) as s:
        s.execute(text("select 1"))
        outer = s.get_transaction()
        for k in TAGGED:
            s.info[k] = [(outer, "outer")]
        s.info[m51_storage._POSTER_KEY] = {"not-a-poster-key"}
        with s.begin_nested():
            pass
        assert all(k in s.info for k in (*TAGGED, m51_storage._POSTER_KEY))   # released savepoint: nothing sent yet

        inner = s.begin_nested()
        for k in TAGGED:
            s.info[k].append((inner, "inner"))
        inner.rollback()
        assert all(s.info[k] == [(outer, "outer")] for k in TAGGED)   # only the rolled-back savepoint's own events dropped

        s.commit()
        assert not any(k in s.info for k in (*TAGGED, m51_storage._POSTER_KEY))   # the real commit takes them


def test_outer_rollback_drops_everything():
    connect_partner_events.install_hook()
    with Session(create_engine("sqlite://")) as s:
        s.execute(text("select 1"))
        s.info["connect_partner"] = [(s.get_transaction(), "outer")]
        s.rollback()
        assert s.info["connect_partner"] == []
