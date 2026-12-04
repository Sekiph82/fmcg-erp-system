"""M53.S01.T003 ERP web step-up through the company IdP (needs M45_DB=1, a disposable PostgreSQL; local OIDC simulator).

An SSO user with no ERP authenticator confirms a sensitive action by signing in again at the IdP (prompt=login, max_age=0).
The callback hands back a per-user, per-action step-up token in the URL fragment and does not start a new session. Refused:
no second factor, an old authentication, a different account, no ERP session."""
import uuid
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from tests.provider_sim.oidc_app import ISSUER
from tests.test_m45_s01_t016_sso import DB, _dispose_engine, _erp, _sign_in, idp  # noqa: F401  (fixtures)

NEXT = "/dashboard/quality/packaging-specs"


async def _step_up(erp, idp_app, email, tamper=None, action="packaging_spec.approve"):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=idp_app), base_url=ISSUER) as idp_c:
        if tamper:
            await idp_c.post("/_control", json={"tamper": tamper})
        r = await erp.get("/api/v1/sso/step-up/start", params={"action": action, "next": NEXT})
        assert r.status_code == 302, r.text
        q = parse_qs(urlparse(r.headers["location"]).query)
        assert q["prompt"] == ["login"] and q["max_age"] == ["0"]       # the IdP must ask again now
        auth = await idp_c.get(r.headers["location"] + "&login_hint=" + email)
        cq = parse_qs(urlparse(auth.headers["location"]).query)
    return await erp.get("/api/v1/sso/callback", params={"code": cq["code"][0], "state": cq["state"][0]})


@DB
@pytest.mark.asyncio
async def test_idp_step_up_for_sso_users(idp):  # noqa: F811
    from sqlalchemy import select
    from app.core.security import hash_password
    from app.core.totp import decode_stepup_token
    from app.db.session import AsyncSessionLocal
    from app.models.identity import SSOConfig
    from app.models.user import User
    from app.services import sso_service as sso
    s = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        amina = User(username=f"amina-{s}", email=f"amina{s}@povu-demo.test", full_name="Amina", hashed_password=hash_password(s + "Aa1!x9"))
        baraka = User(username=f"baraka-{s}", email=f"baraka{s}@povu-demo.test", full_name="Baraka", hashed_password=hash_password(s + "Aa1!x9"))
        for cfg in (await db.execute(select(SSOConfig))).scalars():
            cfg.active = False
        db.add_all([amina, baraka, SSOConfig(name="Local IdP", issuer=ISSUER, client_id="erp-client",
                                             client_secret=sso.encrypt("sim-secret"), active=True)])
        await db.commit()
        a_id, a_email, b_email = str(amina.id), amina.email, baraka.email
    try:
        async with _erp() as anon:                                          # no ERP session: no step-up
            assert (await anon.get("/api/v1/sso/step-up/start", params={"action": "packaging_spec.approve"})).status_code == 401
        async with _erp() as erp:
            r, _ = await _sign_in(erp, idp, a_email)
            assert r.status_code == 302 and "sso_error" not in r.headers["location"]
            assert (await erp.get("/api/v1/sso/step-up/start", params={"action": "../x"})).status_code == 400

            r = await _step_up(erp, idp, a_email)
            loc = r.headers["location"]
            assert r.status_code == 302 and "sso_error" not in loc and urlparse(loc).path == NEXT, loc
            frag = parse_qs(urlparse(loc).fragment)
            tok = decode_stepup_token(frag["stepup"][0])
            assert tok["uid"] == a_id and tok["action"] == "packaging_spec.approve" and frag["stepup_action"] == ["packaging_spec.approve"]
            assert "set-cookie" not in r.headers or "access_token" not in r.headers["set-cookie"]   # no new session

            for email, tamper, words in ((a_email, "no_otp", "second%20factor"), (a_email, "stale_auth", "again%20just%20now"),
                                         (b_email, None, "another%20account")):
                r = await _step_up(erp, idp, email, tamper)
                assert "sso_error" in r.headers["location"] and words in r.headers["location"] and "stepup=" not in r.headers["location"], \
                    (tamper, r.headers["location"])
            me = await erp.get("/api/v1/auth/me")                           # a refused step-up never switched the session
            assert me.status_code == 200 and me.json()["email"] == a_email
    finally:
        async with AsyncSessionLocal() as db:
            for cfg in (await db.execute(select(SSOConfig).where(SSOConfig.active.is_(True)))).scalars():
                cfg.active = False
            await db.commit()
