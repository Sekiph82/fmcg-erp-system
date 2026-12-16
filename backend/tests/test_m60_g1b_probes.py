"""M60 G1b INT-003 remainder: real connection probes (Jumia, Stripe, Flutterwave, social, DocuSign, S3/MinIO, eTIMS, MQTT,
Microsoft 365, SSO, warehouse targets) against the local provider simulators or mock transports. No database, no network."""
import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.core import provider_http
from app.core.config import settings
from app.core.provider_http import set_test_transport
from app.services import connector_test_service as cts
from tests.m51_media_common import setv

S = cts


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    yield
    set_test_transport(None)


def sim(app):
    set_test_transport(httpx.ASGITransport(app=app))


def mock(handler):
    set_test_transport(httpx.MockTransport(handler))


async def state(provider, db=None):
    return (await cts.test_connection(db, provider))["state"]


# ── Jumia ────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_jumia_probe_states(monkeypatch):
    from tests.provider_sim.jumia_app import BASE, SIM_KEY, SIM_USER, create_jumia_app
    sim(create_jumia_app())
    monkeypatch.setattr(settings, "JUMIA_BASE_URL", BASE)
    monkeypatch.setattr(settings, "JUMIA_USER_ID", SIM_USER)
    monkeypatch.setattr(settings, "JUMIA_API_KEY", SIM_KEY)
    assert await state("JUMIA_SELLER") == S.OK
    monkeypatch.setattr(settings, "JUMIA_API_KEY", "wrong-key")
    r = await cts.test_connection(None, "JUMIA_SELLER")
    assert r["state"] == S.AUTH_FAILED and "wrong-key" not in r["detail"]
    mock(lambda req: (_ for _ in ()).throw(httpx.ConnectError("down")))
    monkeypatch.setattr(settings, "JUMIA_API_KEY", SIM_KEY)
    assert await state("JUMIA_SELLER") == S.UNREACHABLE
    monkeypatch.setattr(settings, "JUMIA_API_KEY", "")
    assert await state("JUMIA_SELLER") == S.NOT_CONFIGURED


# ── Stripe and Flutterwave ───────────────────────────────────────────────────────────────────────────────────────

def _card_cfg(monkeypatch, provider, key, secret, base):
    from app.services import card_payment_service as cps, webhook_service

    async def config(db, lock=False, provider="PESAPAL", _p=provider):
        return SimpleNamespace(provider=_p, consumer_key=key, consumer_secret_stored=secret, base_url=base) if key else None
    monkeypatch.setattr(cps, "config", config)
    monkeypatch.setattr(webhook_service, "_read_webhook_secret", lambda v: v)


async def test_stripe_probe_states(monkeypatch):
    from tests.provider_sim.stripe_app import SIM_PK, SIM_SK, create_stripe_app
    app = create_stripe_app()
    sim(app)
    _card_cfg(monkeypatch, "STRIPE", SIM_PK, SIM_SK, "http://stripe-sim.test")
    assert await state("STRIPE", db=object()) == S.OK and ("GET", "/v1/balance") in app.state.sim["calls"]
    _card_cfg(monkeypatch, "STRIPE", SIM_PK, "sk_test_wrong", "http://stripe-sim.test")
    assert await state("STRIPE", db=object()) == S.AUTH_FAILED
    mock(lambda req: httpx.Response(403, json={"error": {"message": "restricted key"}}))
    assert await state("STRIPE", db=object()) == S.PERMISSION_MISSING
    mock(lambda req: (_ for _ in ()).throw(httpx.ConnectError("down")))
    assert await state("STRIPE", db=object()) == S.UNREACHABLE
    _card_cfg(monkeypatch, "STRIPE", "", "", "")
    assert await state("STRIPE", db=object()) == S.NOT_CONFIGURED


async def test_flutterwave_probe_states(monkeypatch):
    from tests.provider_sim.flutterwave_app import SIM_PUBLIC, SIM_SECRET, create_flutterwave_app
    app = create_flutterwave_app()
    sim(app)
    _card_cfg(monkeypatch, "FLUTTERWAVE", SIM_PUBLIC, SIM_SECRET, "http://flutterwave-sim.test/v3")
    assert await state("FLUTTERWAVE", db=object()) == S.OK and ("GET", "/v3/balances") in app.state.sim["calls"]
    _card_cfg(monkeypatch, "FLUTTERWAVE", SIM_PUBLIC, "FLWSECK_TEST-bad", "http://flutterwave-sim.test/v3")
    assert await state("FLUTTERWAVE", db=object()) == S.AUTH_FAILED
    _card_cfg(monkeypatch, "FLUTTERWAVE", "", "", "")
    assert await state("FLUTTERWAVE", db=object()) == S.NOT_CONFIGURED


# ── Social publishing ────────────────────────────────────────────────────────────────────────────────────────────

def _social_tokens(monkeypatch, **tokens):
    for name in ("META_PAGE_ACCESS_TOKEN", "LINKEDIN_SOCIAL_ACCESS_TOKEN", "TIKTOK_SOCIAL_ACCESS_TOKEN",
                 "YOUTUBE_SOCIAL_ACCESS_TOKEN", "X_SOCIAL_ACCESS_TOKEN"):
        setv(monkeypatch, name, tokens.get(name, ""))
    for name, url in (("META_ADS_API_URL", "http://graph.test"), ("LINKEDIN_ADS_API_URL", "http://li.test"),
                      ("TIKTOK_SOCIAL_API_URL", "http://tt.test"), ("YOUTUBE_API_URL", "http://yt.test"), ("X_API_URL", "http://x.test")):
        setv(monkeypatch, name, url)


def _social_handler(bad=None):
    def handler(req):
        host = req.url.host
        if bad == host:
            return {"graph.test": httpx.Response(400, json={"error": {"code": 190, "message": "Invalid OAuth access token."}}),
                    "li.test": httpx.Response(403), "tt.test": httpx.Response(200, json={"error": {"code": "access_token_invalid"}}),
                    "yt.test": httpx.Response(401), "x.test": httpx.Response(403)}[host]
        return {"graph.test": httpx.Response(200, json={"id": "1"}), "li.test": httpx.Response(200, json={"elements": []}),
                "tt.test": httpx.Response(200, json={"data": {}, "error": {"code": "ok"}}),
                "yt.test": httpx.Response(200, json={"items": []}), "x.test": httpx.Response(200, json={"data": {"id": "1"}})}[host]
    return handler


async def test_social_probe_per_network(monkeypatch):
    tokens = dict(META_PAGE_ACCESS_TOKEN="m", LINKEDIN_SOCIAL_ACCESS_TOKEN="l", TIKTOK_SOCIAL_ACCESS_TOKEN="t",
                  YOUTUBE_SOCIAL_ACCESS_TOKEN="y", X_SOCIAL_ACCESS_TOKEN="x")
    _social_tokens(monkeypatch, **tokens)
    mock(_social_handler())
    r = await cts.test_connection(None, "SOCIAL_PUBLISHING")
    assert r["state"] == S.OK and r["probe"] == "adapter" and "5 network" in r["detail"]
    for host, want in (("graph.test", S.AUTH_FAILED), ("li.test", S.PERMISSION_MISSING), ("tt.test", S.AUTH_FAILED),
                       ("yt.test", S.AUTH_FAILED), ("x.test", S.PERMISSION_MISSING)):
        mock(_social_handler(bad=host))
        r = await cts.test_connection(None, "SOCIAL_PUBLISHING")
        assert r["state"] == want, (host, r)
    mock(lambda req: (_ for _ in ()).throw(httpx.ConnectError("down")))
    assert await state("SOCIAL_PUBLISHING") == S.UNREACHABLE
    _social_tokens(monkeypatch)
    assert await state("SOCIAL_PUBLISHING") == S.NOT_CONFIGURED


async def test_social_probe_only_tests_networks_that_have_a_token(monkeypatch):
    _social_tokens(monkeypatch, X_SOCIAL_ACCESS_TOKEN="x")
    seen = []
    mock(lambda req: (seen.append(req.url.host), httpx.Response(200, json={"data": {}}))[1])
    assert await state("SOCIAL_PUBLISHING") == S.OK and seen == ["x.test"]


# ── DocuSign ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _keys():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return (k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode(),
            k.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode())


async def test_docusign_probe_states():
    from app.services import esign_provider_service as esp
    from tests.provider_sim.esign_app import create_esign_app, sim_esign_settings
    priv, pub = _keys()
    app = create_esign_app()
    app.state.sim["ds_public_key"] = pub
    sim(app)
    row = SimpleNamespace(settings=sim_esign_settings("http://esign.test")["DOCUSIGN"], live_enabled=False,
                          secrets_sealed=esp._seal({"private_key_pem": priv, "connect_hmac_key": "k"}), updated_by=None)

    class Db:
        rows = {"DOCUSIGN": row}

        async def get(self, model, key):
            return self.rows.get(key)
    db = Db()
    esp._TOKENS.clear()
    assert await state("ESIGN", db) == S.OK
    app.state.sim["consent"] = False
    esp._TOKENS.clear()
    assert await state("ESIGN", db) == S.PERMISSION_MISSING
    app.state.sim["consent"] = True
    wrong_priv, _ = _keys()
    db.rows = {"DOCUSIGN": SimpleNamespace(**{**row.__dict__, "secrets_sealed": esp._seal({"private_key_pem": wrong_priv, "connect_hmac_key": "k"})})}
    assert await state("ESIGN", db) == S.AUTH_FAILED
    db.rows = {}
    assert await state("ESIGN", db) == S.NOT_CONFIGURED
    esp._TOKENS.clear()


# ── S3 / MinIO ───────────────────────────────────────────────────────────────────────────────────────────────────

def _s3_settings(monkeypatch, key="povu-key", bucket="povu-bucket", backend="s3"):
    for k, v in (("M51_STORAGE_BACKEND", backend), ("M51_S3_ENDPOINT", "http://s3-sim.test"), ("M51_S3_BUCKET", bucket),
                 ("M51_S3_ACCESS_KEY", key), ("M51_S3_SECRET_KEY", "povu-secret"), ("M51_S3_BACKOFF", 0.0)):
        setv(monkeypatch, k, v)


async def test_object_storage_probe_states(monkeypatch):
    from tests.provider_sim import s3_app
    sim(s3_app.app)
    monkeypatch.setattr(s3_app, "ACCESS_KEY", "povu-key")
    _s3_settings(monkeypatch)
    assert await state("OBJECT_STORAGE") == S.OK
    _s3_settings(monkeypatch, key="other-key")
    assert await state("OBJECT_STORAGE") == S.AUTH_FAILED
    _s3_settings(monkeypatch, bucket="missing-bucket")
    assert await state("OBJECT_STORAGE") == S.NOT_CONFIGURED
    mock(lambda req: httpx.Response(403, text="<Error><Code>AccessDenied</Code></Error>"))
    _s3_settings(monkeypatch)
    assert await state("OBJECT_STORAGE") == S.PERMISSION_MISSING
    mock(lambda req: (_ for _ in ()).throw(httpx.ConnectError("down")))
    assert await state("OBJECT_STORAGE") == S.UNREACHABLE
    _s3_settings(monkeypatch, key="")
    assert await state("OBJECT_STORAGE") == S.NOT_CONFIGURED


async def test_object_storage_local_backend_checks_the_directory(monkeypatch, tmp_path):
    setv(monkeypatch, "M51_STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "MEDIA_STORAGE_PATH", str(tmp_path / "media"))
    r = await cts.test_connection(None, "OBJECT_STORAGE")
    assert r["state"] == S.INTERNAL_OK and "Local disk" in r["detail"] and (tmp_path / "media").is_dir()   # INT-R027


# ── eTIMS ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _etims(monkeypatch, **kw):
    base = dict(ETIMS_PROVIDER="oscu", ETIMS_API_URL="http://oscu.test", ETIMS_PIN="P000000000X", ETIMS_BRANCH_ID="00",
                ETIMS_DEVICE_SERIAL_NO="SER1", ETIMS_CMC_KEY="", ETIMS_FIELD_MAP_JSON="")
    base.update(kw)
    for k, v in base.items():
        monkeypatch.setattr(settings, k, v)


async def test_etims_probe_is_provider_aware(monkeypatch):
    from tests.provider_sim.etims_oscu_app import CMC_KEY, create_etims_oscu_app
    _etims(monkeypatch, ETIMS_PROVIDER="simulation")
    r = await cts.test_connection(None, "ETIMS")
    assert r["state"] == S.SIMULATED and "Simulation" in r["detail"]                                   # INT-R027
    app = create_etims_oscu_app()
    sim(app)
    _etims(monkeypatch)
    assert await state("ETIMS") == S.OK and "/selectInitOsdcInfo" in app.state.calls            # no key yet: device initialisation
    _etims(monkeypatch, ETIMS_CMC_KEY=CMC_KEY)
    assert await state("ETIMS") == S.OK and "/selectCodeList" in app.state.calls                # key known: read-only code list
    _etims(monkeypatch, ETIMS_CMC_KEY="WRONG-KEY")
    assert await state("ETIMS") == S.AUTH_FAILED
    app.state.down = True
    assert await state("ETIMS") == S.UNREACHABLE
    _etims(monkeypatch, ETIMS_PIN="")
    assert await state("ETIMS") == S.NOT_CONFIGURED
    _etims(monkeypatch, ETIMS_DEVICE_SERIAL_NO="")
    assert await state("ETIMS") == S.NOT_CONFIGURED
    _etims(monkeypatch, ETIMS_PROVIDER="http", ETIMS_API_URL="http://mw.test")
    mock(lambda req: httpx.Response(401))
    assert await state("ETIMS") == S.AUTH_FAILED
    mock(lambda req: httpx.Response(200))
    assert await state("ETIMS") == S.OK


# ── MQTT ─────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _broker(user="plant", password="pw", allow_prefix="fmcg/"):
    async def serve(reader, writer):
        try:
            head = await reader.readexactly(1)
            mult, n = 1, 0
            while True:
                b = (await reader.readexactly(1))[0]
                n += (b & 127) * mult
                mult *= 128
                if not b & 128:
                    break
            body = await reader.readexactly(n)
            assert head[0] == 0x10
            ln = int.from_bytes(body[0:2], "big")
            flags, i = body[2 + ln + 1], 2 + ln + 2 + 2
            i += 2 + int.from_bytes(body[i:i + 2], "big")                      # client id
            u = p = ""
            if flags & 0x80:
                k = int.from_bytes(body[i:i + 2], "big")
                u, i = body[i + 2:i + 2 + k].decode(), i + 2 + k
            if flags & 0x40:
                k = int.from_bytes(body[i:i + 2], "big")
                p = body[i + 2:i + 2 + k].decode()
            if (u, p) != (user, password):
                writer.write(b"\x20\x02\x00\x04")
                await writer.drain()
                return
            writer.write(b"\x20\x02\x00\x00")
            await writer.drain()
            sub = await reader.readexactly(1)
            if sub[0] != 0x82:
                return
            n2 = (await reader.readexactly(1))[0]
            data = await reader.readexactly(n2)
            tl = int.from_bytes(data[2:4], "big")
            topic = data[4:4 + tl].decode().split("/", 2)[-1] if data[4:10] == b"$share" else data[4:4 + tl].decode()
            writer.write(b"\x90\x03" + data[0:2] + (b"\x01" if topic.startswith(allow_prefix) else b"\x80"))
            await writer.drain()
            await reader.read(2)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


def _mqtt(monkeypatch, port, user="plant", password="pw", topics="fmcg/iot/#"):
    for k, v in (("MQTT_BROKER_URL", f"mqtt://127.0.0.1:{port}"), ("MQTT_USERNAME", user), ("MQTT_PASSWORD", password),
                 ("MQTT_TOPICS", topics), ("MQTT_SHARED_GROUP", "fmcg-erp")):
        monkeypatch.setattr(settings, k, v)


async def test_mqtt_probe_login_and_topic_permission(monkeypatch):
    server, port = await _broker()
    try:
        _mqtt(monkeypatch, port)
        assert await state("IOT") == S.OK
        _mqtt(monkeypatch, port, password="bad")
        assert await state("IOT") == S.AUTH_FAILED
        _mqtt(monkeypatch, port, topics="secret/#")
        r = await cts.test_connection(None, "IOT")
        assert r["state"] == S.PERMISSION_MISSING and "subscription" in r["detail"]
    finally:
        server.close()
    _mqtt(monkeypatch, port)
    assert await state("IOT") == S.UNREACHABLE
    monkeypatch.setattr(settings, "MQTT_BROKER_URL", "")
    assert await state("IOT") == S.NOT_CONFIGURED


async def test_mqtt_probe_respects_egress_and_production_tls(monkeypatch):
    monkeypatch.setattr(settings, "MQTT_BROKER_URL", "mqtt://broker.example.com:1883")
    r = await cts.test_connection(None, "IOT")
    assert r["state"] == S.UNREACHABLE and "egress" in r["detail"].lower()
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert await state("IOT") == S.NOT_CONFIGURED                                          # production needs mqtts://


# ── Microsoft 365 ────────────────────────────────────────────────────────────────────────────────────────────────

async def test_microsoft_probe_app_token(monkeypatch):
    from tests.provider_sim.app import create_app, sim_settings
    sim(create_app())
    for k, v in sim_settings("http://sim.test").items():
        monkeypatch.setattr(settings, k, v)
    monkeypatch.setattr(settings, "MICROSOFT_OAUTH_TENANT", "5f1e2d3c-0000-4000-8000-000000000001")
    assert await state("CALENDAR_SYNC") == S.OK and await state("EMAIL_SYNC") == S.OK
    monkeypatch.setattr(settings, "MICROSOFT_OAUTH_CLIENT_SECRET", "wrong")
    assert await state("CALENDAR_SYNC") == S.AUTH_FAILED
    mock(lambda req: httpx.Response(400, json={"error": "unauthorized_client"}))
    assert await state("CALENDAR_SYNC") == S.PERMISSION_MISSING
    mock(lambda req: (_ for _ in ()).throw(httpx.ConnectError("down")))
    assert await state("CALENDAR_SYNC") == S.UNREACHABLE
    monkeypatch.setattr(settings, "MICROSOFT_OAUTH_CLIENT_ID", "")
    assert await state("CALENDAR_SYNC") == S.NOT_CONFIGURED


async def test_microsoft_probe_multi_tenant_needs_a_connected_account(monkeypatch):
    monkeypatch.setattr(settings, "MICROSOFT_OAUTH_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "MICROSOFT_OAUTH_CLIENT_SECRET", "secret")
    monkeypatch.setattr(settings, "MICROSOFT_OAUTH_TENANT", "common")
    r = await cts.test_connection(None, "CALENDAR_SYNC")
    assert r["state"] == S.NOT_CONFIGURED and "connected account" in r["detail"]       # never a blanket OK


# ── SSO ──────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_oidc_probe_states(monkeypatch):
    from app.services import connector_probes as cp, sso_service
    from tests.provider_sim.oidc_app import ISSUER, create_oidc_app
    sim(create_oidc_app("povu-client", "povu-secret"))
    cfg = SimpleNamespace(issuer=ISSUER, client_id="povu-client", client_secret=sso_service.encrypt("povu-secret"))
    assert (await cp._oidc_probe(cfg))[0] == S.OK
    cfg.client_secret = sso_service.encrypt("wrong-secret")
    assert (await cp._oidc_probe(cfg))[0] == S.AUTH_FAILED
    cfg.issuer = ISSUER + "/other"
    assert (await cp._oidc_probe(cfg))[0] == S.UNREACHABLE
    mock(lambda req: (_ for _ in ()).throw(httpx.ConnectError("down")))
    assert (await cp._oidc_probe(SimpleNamespace(issuer=ISSUER, client_id="a", client_secret=None)))[0] == S.UNREACHABLE


async def test_oidc_probe_client_refused_by_token_endpoint(monkeypatch):
    from app.services import connector_probes as cp, sso_service
    issuer = "http://idp.test"

    def handler(req):
        p = req.url.path
        if p.endswith("openid-configuration"):
            return httpx.Response(200, json={"issuer": issuer, "token_endpoint": issuer + "/token", "jwks_uri": issuer + "/jwks"})
        if p == "/jwks":
            return httpx.Response(200, json={"keys": [{"kid": "k"}]})
        return httpx.Response(401, json={"error": "invalid_client"})
    mock(handler)
    cfg = SimpleNamespace(issuer=issuer, client_id="c", client_secret=sso_service.encrypt("s"))
    state_, detail = await cp._oidc_probe(cfg)
    assert state_ == S.AUTH_FAILED and "client" in detail


async def test_saml_probe_certificate_and_endpoint(monkeypatch):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    from app.services import connector_probes as cp
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "idp.povu-demo.test")])

    def cert(days):
        now = datetime.now(timezone.utc)
        c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
             .not_valid_before(now - timedelta(days=400)).not_valid_after(now + timedelta(days=days)).sign(key, hashes.SHA256()))
        return c.public_bytes(serialization.Encoding.PEM).decode()
    mock(lambda req: httpx.Response(200, text="<html/>"))
    ok = SimpleNamespace(idp_x509_cert=cert(30), idp_sso_url="http://idp.test/sso")
    assert (await cp._saml_probe(ok))[0] == S.OK
    assert (await cp._saml_probe(SimpleNamespace(idp_x509_cert=cert(-5), idp_sso_url="http://idp.test/sso")))[0] == S.AUTH_FAILED
    assert (await cp._saml_probe(SimpleNamespace(idp_x509_cert="not a certificate", idp_sso_url="http://idp.test/sso")))[0] == S.AUTH_FAILED
    mock(lambda req: httpx.Response(503))
    assert (await cp._saml_probe(ok))[0] == S.UNREACHABLE


async def test_sso_without_database_is_not_configured():
    assert await state("SSO") == S.NOT_CONFIGURED


# ── Warehouse export targets ─────────────────────────────────────────────────────────────────────────────────────

async def test_warehouse_target_probes(monkeypatch, tmp_path):
    from app.services import connector_probes as cp, warehouse_export_service as wes
    from tests.provider_sim import s3_app
    t = SimpleNamespace(kind="LOCAL_DIR", name="local", config={"dir": str(tmp_path / "out")}, secret=None)
    assert (await cp._warehouse_target(wes, t))[0] == S.OK
    assert (await cp._warehouse_target(wes, SimpleNamespace(kind="LOCAL_DIR", name="x", config={}, secret=None)))[0] == S.NOT_CONFIGURED
    sim(s3_app.app)
    monkeypatch.setattr(s3_app, "ACCESS_KEY", "minio-key")
    cfg = {"endpoint_url": "http://s3-sim.test", "bucket": "povu-dw", "access_key": "minio-key"}
    t = SimpleNamespace(kind="S3", name="minio", config=cfg, secret=wes.encrypt("minio-secret"))
    assert (await cp._warehouse_target(wes, t))[0] == S.OK
    t.config = {**cfg, "access_key": "wrong"}
    assert (await cp._warehouse_target(wes, t))[0] == S.AUTH_FAILED
    t.config = {**cfg, "bucket": ""}
    assert (await cp._warehouse_target(wes, t))[0] == S.NOT_CONFIGURED
    t = SimpleNamespace(kind="S3", name="away", config={**cfg, "endpoint_url": "https://minio.example.com"}, secret=wes.encrypt("s"))
    assert (await cp._warehouse_target(wes, t))[0] == S.UNREACHABLE                          # egress guard, nothing sent


async def test_warehouse_postgres_probe_unreachable_and_bad_dsn():
    from app.services import connector_probes as cp, warehouse_export_service as wes
    t = SimpleNamespace(kind="POSTGRES", name="pg", config={}, secret=wes.encrypt("postgresql://u:p@127.0.0.1:1/db"))
    assert (await cp._warehouse_target(wes, t))[0] == S.UNREACHABLE
    t.secret = wes.encrypt("postgresql://u:p@127.0.0.1:1/db?host=evil")
    assert (await cp._warehouse_target(wes, t))[0] == S.NOT_CONFIGURED


async def test_warehouse_without_database_is_not_configured():
    assert await state("WAREHOUSE_EXPORT") == S.NOT_CONFIGURED


def test_every_g1b_connector_has_a_real_probe():
    from app.services import connector_probes as cp
    for provider in ("JUMIA_SELLER", "STRIPE", "FLUTTERWAVE", "SOCIAL_PUBLISHING", "ESIGN", "OBJECT_STORAGE", "ETIMS", "IOT",
                     "CALENDAR_SYNC", "EMAIL_SYNC", "SSO", "WAREHOUSE_EXPORT"):
        assert provider in cts.PROBES and provider in cp.PROBES, provider
    out = json.dumps(list(cts.STATES))
    assert "AUTH_FAILED" in out
