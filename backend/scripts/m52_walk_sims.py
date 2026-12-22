#!/usr/bin/env python
"""M52.S02.T046 walkthrough launcher: the M48-M49 provider simulators and a backend wired to them (synthetic, local only).

    python backend/scripts/m52_walk_sims.py sims                 provider simulators on 127.0.0.1:8765
    python backend/scripts/m52_walk_sims.py https-media         the same simulators over TLS on :8766 (media files the app downloads); backend needs SSL_CERT_FILE=<cert>
    python backend/scripts/m52_walk_sims.py backend <phase>      ERP backend on :8262; phase = ads | audience | social | web
      web: Google/Microsoft OAuth + Gmail/Graph/Calendar (base simulator), Search Console/CrUX (/seo), LLM HTTP (/llm, AI_PROVIDER=anthropic),
           Twilio voice + OpenAI transcription (/voice2); Snowflake/BigQuery warehouse targets point at /wh in the UI (override URLs)
Env: DATABASE_URL (postgresql+asyncpg, disposable DB), M52_BACKEND_PORT (8262), M52_FRONTEND_ORIGIN (http://localhost:3252),
     M52_EXTRA_ORIGINS (optional, comma-separated: more trusted browser origins, e.g. the POVU CONNECT app for partner phone sign-in),
     M52_SIM_BASE (http://127.0.0.1:8765), M52_SMTP (web phase, optional: host:port of a local Mailpit SMTP side for campaign mail).
The provider URL settings are shared between simulators (Meta/Google/LinkedIn/TikTok ads vs. audience sync), so the backend is
restarted per phase, exactly like the M49 gate walk. PROVIDER_EGRESS=local: nothing can reach a real provider.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)
os.chdir(BACKEND)
SIM = os.environ.get("M52_SIM_BASE", "http://127.0.0.1:8765")
PORT = int(os.environ.get("M52_BACKEND_PORT", "8262"))
ORIGIN = os.environ.get("M52_FRONTEND_ORIGIN", "http://localhost:3252")
import uvicorn  # noqa: E402


def prefixed(prefix, sub):
    """Mounted simulators build absolute URLs (upload URLs, Location) from request.base_url, which ignores the mount prefix."""
    async def asgi(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "app_root_path": prefix}
        await sub(scope, receive, send)
    return asgi

if sys.argv[1] == "sims":
    from tests.provider_sim.app import create_app
    from tests.provider_sim.ads_app import create_ads_app
    from tests.provider_sim.social_app import create_social_app
    from tests.provider_sim.audience_sync_app import create_audience_sync_app
    from tests.provider_sim.seo_m51_app import create_app as create_seo_app
    from tests.provider_sim.llm_app import make_app as create_llm_app
    from tests.provider_sim.voice2_app import create_app as create_voice2_app
    from tests.provider_sim.warehouse_app import create_warehouse_app
    from tests.provider_sim.card_app import create_card_app
    from tests.provider_sim.flutterwave_app import create_flutterwave_app
    from tests.provider_sim.cbk_app import create_cbk_app   # VO-FX: stand-in for the CBK exchange-rate page
    # TikTok PULL_FROM_URL ownership: the simulator verifies this prefix; the walk serves its clip files from the https-media simulator
    from tests.provider_sim import social_app as _sa, social_m49_app as _sm
    _sa.VERIFIED_PREFIX = _sm.VERIFIED = os.environ.get("M52_MEDIA_BASE", "https://localhost:8766/social").rstrip("/") + "/videos/"
    from tests.provider_sim.ads_lists_app import create_lists_app
    _aud = create_audience_sync_app()
    _aud.mount("/", create_lists_app())   # conversion upload endpoints (Meta CAPI, Google uploadClickConversions, LinkedIn conversionEvents, TikTok event/track) answer under /aud too
    app = create_app()
    from tests.provider_sim.prospecting_m50_app import create_app as create_pros_app   # R23-9: Brave search + fixture pages; its result URLs are root paths
    app.router.routes.extend(r for r in create_pros_app().router.routes if getattr(r, "path", "").startswith(("/brave/", "/pdl/", "/site/")))
    for prefix, sub in (("/ads", create_ads_app()), ("/social", create_social_app()), ("/aud", _aud), ("/seo", create_seo_app()), ("/llm", create_llm_app()), ("/voice2", create_voice2_app()), ("/wh", create_warehouse_app()), ("/pesapal", create_card_app()), ("/flw", create_flutterwave_app()), ("/cbk", create_cbk_app())):
        app.mount(prefix, prefixed(prefix, sub))
    uvicorn.run(app, host="127.0.0.1", port=int(SIM.rsplit(":", 1)[1]))
    sys.exit()

if sys.argv[1] == "https-media":
    # The simulators speak http, but the app only accepts https media URLs and downloads video/image bytes itself. Serve the same
    # simulator app over TLS with a throwaway self-signed certificate for localhost; the backend trusts it through SSL_CERT_FILE.
    import datetime as dt, ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    cdir = os.environ.get("M52_CERT_DIR") or os.path.join(os.environ.get("TEMP", "/tmp"), "m52_sim_cert")
    os.makedirs(cdir, exist_ok=True)
    crt, key = os.path.join(cdir, "cert.pem"), os.path.join(cdir, "key.pem")
    if not os.path.exists(crt):
        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
        now = dt.datetime.now(dt.timezone.utc)
        c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key()).serial_number(x509.random_serial_number())
             .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=30))
             .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
             .sign(k, hashes.SHA256()))
        open(crt, "wb").write(c.public_bytes(serialization.Encoding.PEM))
        open(key, "wb").write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    print("cert", crt, flush=True)
    from tests.provider_sim.app import create_app
    from tests.provider_sim.social_app import create_social_app
    app = create_app()
    app.mount("/social", prefixed("/social", create_social_app()))
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("M52_MEDIA_PORT", "8766")), ssl_keyfile=key, ssl_certfile=crt)
    sys.exit()

if sys.argv[1] == "brand-vault":   # VO-BV: the real Brand Vault server code on sqlite in a temp folder (webhook worker off)
    import tempfile
    sys.path.insert(0, os.environ.get("POVU_VAULT_SERVER_DIR", "C:/Users/sekip/Desktop/POVU-Brand-Vault/server"))
    from povu_vault.app import create_app as create_vault_app
    from povu_vault.config import Settings as VaultSettings
    tmp = tempfile.mkdtemp(prefix="m52-vault-")
    vs = VaultSettings(database_url=f"sqlite:///{tmp}/v.db", storage_path=f"{tmp}/blobs", webhook_worker=False,
                       bootstrap_admin_key=os.environ["M52_VAULT_ADMIN_KEY"])
    uvicorn.run(create_vault_app(vs), host="127.0.0.1", port=int(os.environ.get("M52_VAULT_PORT", "8770")))
    sys.exit()

phase = sys.argv[2]
ORIGINS = [ORIGIN] + [o.strip() for o in os.environ.get("M52_EXTRA_ORIGINS", "").split(",") if o.strip()]
os.environ.update({"BACKEND_CORS_ORIGINS": json.dumps(ORIGINS), "PUBLIC_APP_URL": ORIGIN, "PUBLIC_API_URL": f"http://localhost:{PORT}",
                   "SEED_INITIAL_ADMIN": "false", "SEED_DEMO_DATA": "false", "PROVIDER_EGRESS": "local",
                   "TRUSTED_PROXIES": "127.0.0.1/32"})
from app.core.config import settings  # noqa: E402
from tests.provider_sim.ads_app import ads_sim_settings  # noqa: E402
from tests.provider_sim.social_app import social_sim_settings, m49_sim_settings  # noqa: E402

vals = {}
if phase == "ads":
    vals.update(ads_sim_settings(f"{SIM}/ads"), LINKEDIN_ADS_ACCESS_TIER=os.environ.get("M52_LINKEDIN_TIER", "standard"))   # "development" shows the read-only tier
elif phase == "audience":
    vals.update(ads_sim_settings(f"{SIM}/aud"), LINKEDIN_ADS_ACCESS_TIER="standard", AUDIENCE_EXPORT_ENABLED=True,
                GOOGLE_DATA_MANAGER_API_URL=f"{SIM}/aud/datamanager", GOOGLE_CUSTOMER_MATCH_TOS_ACCEPTED=True,
                # conversion upload targets on the simulator (synthetic ids, same as test_m47_s01_t010_platform_depth.py)
                META_PIXEL_ID="998877", GOOGLE_ADS_CONVERSION_ACTION="customers/4445556666/conversionActions/55",
                LINKEDIN_ADS_CONVERSION_ID="7311", TIKTOK_EVENT_SOURCE_ID="TTSRC9")
    from app.services import audience_sync_adapters as ad
    ad.MINIMUMS["meta"] = (3, False, "Meta simulator minimum (documented 100)")
    ad.MINIMUMS["tiktok"] = (3, True, "TikTok simulator minimum (documented 1,000)")
    # simulator only: the M52 persona segments are small, so the lookalike / predictive-audience seed minimums (documented 100 TikTok, 300 LinkedIn) are lowered
    ad.SEED_MIN.update({"meta": 3, "tiktok": 3, "linkedin": 3})
elif phase == "social":
    vals.update(social_sim_settings(f"{SIM}/social"), **m49_sim_settings(f"{SIM}/social"),
                TIKTOK_VERIFIED_URL_PREFIXES=os.environ.get("M52_MEDIA_BASE", "https://localhost:8766/social").rstrip("/") + "/videos/",
                SOCIAL_PUBLISHING_ENABLED=True, SOCIAL_STATUS_BACKOFF_SECONDS=0.0, SOCIAL_STATUS_POLL_SECONDS=0,
                # the X matrix publishes 5 posts per locale x viewport (30 a pass) against the simulator; the app's own 17/day
                # tweets.create guard (X free tier) is covered by its unit tests, so the walk lifts it rather than spreading over days
                X_POSTS_PER_DAY=int(os.environ.get("M52_X_POSTS_PER_DAY", "500")))
elif phase == "web":
    from tests.provider_sim.app import sim_settings as base_sim
    from tests.provider_sim.seo_m51_app import sim_settings as seo_sim
    from tests.provider_sim.llm_app import sim_settings as llm_sim
    from tests.provider_sim.voice2_app import sim_settings as voice2_sim
    from tests.provider_sim.prospecting_m50_app import sim_settings as pros_sim
    vals.update(base_sim(SIM), **seo_sim(f"{SIM}/seo"), **llm_sim(f"{SIM}/llm"), **pros_sim(SIM), AI_PROVIDER="anthropic")
    vals.update({k: v for k, v in voice2_sim(f"{SIM}/voice2").items() if k != "PUBLIC_API_URL"})   # Twilio voice (click-to-call); keeps this backend's own public URL
    from tests.provider_sim.flutterwave_app import SIM_HASH as FLW_HASH   # FI-2: webhook verif-hash the Flutterwave simulator sends
    vals.update(FLUTTERWAVE_SECRET_HASH=FLW_HASH)
    vals.update(CBK_RATES_URL=os.environ.get("M52_CBK_URL") or f"{SIM}/cbk/")   # VO-FX: the rate fetch reads the simulator, never the real CBK site
    if os.environ.get("M52_PDF_RENDER"):   # VO-DT: local pdf-render sidecar (host:port) with a throwaway walk token
        hp = os.environ["M52_PDF_RENDER"]
        hosts = [h for h in (vals.get("INTERNAL_SERVICE_HOSTS") or os.environ.get("INTERNAL_SERVICE_HOSTS", "")).split(",") if h.strip()]
        vals.update(PDF_RENDER_URL=f"http://{hp}", INTERNAL_SERVICE_HOSTS=",".join(hosts + [hp]), INTERNAL_SERVICE_TOKEN=os.environ["M52_INTERNAL_TOKEN"])
    if os.environ.get("M52_BRAND_VAULT_URL"):   # VO-BV: the local Brand Vault server (mode brand-vault) and its erp-role key
        vals.update(BRAND_VAULT_URL=os.environ["M52_BRAND_VAULT_URL"], BRAND_VAULT_API_KEY=os.environ["M52_BRAND_VAULT_KEY"])
    if os.environ.get("M52_SMTP"):   # MK-1/MK-2: campaign mail goes to a local Mailpit (host:port of its SMTP side), no auth, no TLS
        host, port = os.environ["M52_SMTP"].rsplit(":", 1)
        vals.update(CRM_OUTBOUND_EMAIL_ENABLED=True, SMTP_HOST=host, SMTP_PORT=int(port), SMTP_USE_TLS=False, SMTP_USERNAME="")
else:
    sys.exit("phase must be ads, audience, social or web")
for k, v in vals.items():
    if k in type(settings).model_fields:
        setattr(settings, k, v)
    else:
        settings.__dict__[k] = v
if phase in ("web", "ads", "audience", "social"):   # several companies (persona seed): a company without stored keys would not inherit the simulator keys
    # With several active companies (the persona seed adds two) a company without stored provider keys never inherits the .env keys
    # (config.py N3), so the simulator keys would be invisible to every persona: give each company's overlay the simulator values.
    from app.services import provider_credentials as _pc
    _orig_apply = _pc.apply

    async def _apply_with_sim_keys(db):
        await _orig_apply(db)
        from app.core.config import COMPANY_OVERLAYS, CREDENTIAL_ATTRS
        from app.core.tenant_context import current_company_id
        from sqlalchemy import text
        cid = current_company_id.get() or (await db.execute(text("SELECT app_default_company_id()"))).scalar()
        ov = COMPANY_OVERLAYS.setdefault(cid, {})
        for k, v in vals.items():
            if k in CREDENTIAL_ATTRS:
                ov.setdefault(k, v)
    _pc.apply = _apply_with_sim_keys
from app.main import app  # noqa: E402
uvicorn.run(app, host="127.0.0.1", port=PORT)
