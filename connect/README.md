# POVU CONNECT: local stack (M53)

POVU CONNECT is the upstream Matrix stack, used unmodified and configured for POVU:
- **Synapse** homeserver: chat events, media, push rules.
- **POVU CONNECT app** (`connect/app`, our code, AGPL-3.0-or-later): the mobile-first installable PWA at `/`, built on the pinned matrix-js-sdk and Element's Compound design system. Element Web does not support phones, so people use this app.
- **Element Web** at `/element/`: the desktop client and advanced settings (devices, encryption keys). Phones that open it are sent back to `/`.
- **matrix-js-sdk**: the app's client library, and the ERP bridge/bot later.

The ERP stays the authority for accounts, roles and business data. Synapse holds the chat events in its own PostgreSQL (separate container, role, volume and credentials from the ERP database).

Exact versions, image digests, commits and source hashes are in [UPSTREAM.lock.json](UPSTREAM.lock.json). The technology choice is in [TECH_DECISION.md](TECH_DECISION.md).

## Run (local, synthetic data only)

```
bash connect/scripts/init.sh                       # once: connect/.local/ with DB password, Synapse secrets, signing key
bash connect/scripts/fetch_sources.sh              # once: verified upstream sources and the Element banner module
cd connect/app && npm ci && npm run build && cd ../..   # the app; the proxy serves connect/app/dist
docker compose -f connect/docker-compose.connect.yml --env-file connect/.local/.env up -d
# http://localhost:8448                            # POVU CONNECT app; /element/ = Element Web; loopback only
cd connect/sdk-smoke && npm ci && cd .. && node sdk-smoke/smoke.mjs   # 12 server checks with the pinned SDK
```

To create a test user, use the shared secret inside the container (open registration is off):

```
docker compose -f connect/docker-compose.connect.yml --env-file connect/.local/.env exec synapse register_new_matrix_user -u <name> --no-admin -c /data/secrets.yaml http://localhost:8008
```

The app: chat list (search, unread counts, invitations, pinned and archived chats), conversations (send, reply, edit, delete with confirmation, reactions, sent and read state, typing, photos and files, camera, voice notes, older messages), chat menu (mute, pin, archive, block in direct chats), profile (display name, language, blocked people, sign out) and ERP links (Orders, Alerts) that open POVU ERP, where ERP permissions apply. Calls arrive with M55. Strings in English, Swahili and Turkish (`app/src/i18n.ts`). In private (encrypted) chats, photos, files and voice notes are encrypted on the device before upload (AES-CTR-256, SHA-256 checked before decrypting), as the Matrix spec requires. Business chats say on screen that the company can read and keep them.

Logo: the owner's POVU CONNECT logo from the Brand Vault (`POVU-Brand-Vault/brand/logos/POVU Connect Logo.png`, SHA-256 `af1a4660502451eb…`), used whole and uncropped. `connect/brand/logo/povu-connect-logo.webp` is a 960x640 web copy (login screen, Element login header and banner). `connect/brand/icons/app/` holds the app icons shown on phones and desktops (32/180/192/512, maskable 512 at 80%, favicon), made from the Vault's phone icon `POVU-Brand-Vault/brand/icons/Povu Connect telefon logosu.png` (SHA-256 `9e481560d1a297ae…`) on white; the favicon and 32 px keep its transparency. When either Vault file changes, regenerate these files from it.

Element Web in Swahili: `connect/i18n/sw.json` (a complete first translation of Element's strings, awaiting a native review) and `connect/i18n/languages.json` (Element's language list plus `sw`). The proxy serves both under `/element/i18n/`. When the Element image is updated, take the new list from `/element/i18n/languages.json` of the plain image, save it as `i18n/.upstream-languages.json`, add `"sw": "sw.json"`, and translate any new English keys.

Accounts for real people are provisioned from the ERP (M53.S01.T003), not by hand.

Stop the stack with `docker compose ... down`. To remove all local data, also delete `connect/.local/`.

## Security defaults (connect/synapse/homeserver.yaml, connect/element/config.json, connect/proxy/Caddyfile)

- No federation listener and an empty federation whitelist. No trusted key servers. New rooms are created non-federating.
- Registration is off; there is no guest access and no identity server, 3PID lookup or 3PID login.
- No URL previews, no metrics or stats reporting, and no integration manager. Calls only through the self-hosted Element Call / LiveKit stack (no Jitsi, no external call servers).
- The user directory only finds people you share a room with. Profiles need authentication and are limited to shared rooms. Login is rate limited.
- The Synapse admin API returns 404 at the proxy. Use it from inside the container only.
- Secrets live only in `connect/.local/` (gitignored), created by `scripts/init.sh`: registration secret, macaroon key, form secret, DB password and signing key.
- The proxy publishes on 127.0.0.1 only. `http://localhost` is a secure context in browsers, so Element's crypto works without a local CA.
- New devices: the POVU CONNECT app restores encrypted history with the person's key backup (recovery key, Profile tab; `e2e/backup.mjs`). Interactive device verification (emoji/QR cross-signing) is not rebuilt in the app: people who need it (for example security staff) use Element Web (`/element/`) with the same account and verify there. The app does not show a verification badge.

## Identity provider (connect/idp, local gate)

One Keycloak realm `povu` (Keycloak 26.8.2, pinned by digest) signs people in to POVU ERP, POVU CONNECT, FormuLab and PackLab. The ERP stays an OIDC client.

```
bash connect/idp/init.sh                       # connect/.local/idp/.env: secrets and test seeds, never printed
docker compose -f connect/idp/docker-compose.idp.yml --env-file connect/.local/idp/.env up -d
python -I connect/idp/configure_realm.py connect/.local/idp/.env   # amr tags (pwd/otp) and ERP service scopes
python -I connect/idp/verify_idp.py connect/.local/idp/.env        # end-to-end checks, prints no secret
```

- Issuer `http://localhost:8180/realms/povu`; token endpoint `<issuer>/protocol/openid-connect/token`. Loopback only.
- `formulab-server`, `packlab-server`: client credentials, access token `aud` contains `povu-erp-api`, `azp` = client id. Secrets: `FORMULAB_SERVER_SECRET`, `PACKLAB_SERVER_SECRET` in `connect/.local/idp/.env`.
- `formulab-desktop`, `packlab-desktop`: public clients, PKCE S256, loopback redirect `http://127.0.0.1:<any port>/...`; person tokens carry `amr` (`pwd`, `otp`) and `auth_time` for ERP step-up. Non-loopback redirects are refused.
- `erp-web`, `povu-connect`: confidential clients for the ERP web and Synapse OIDC (M53.S01.T003).
- No self-registration, no password reset by email, brute-force protection, passwords of 12+ characters.
- `owner`: the only real person. One-time password in `connect/.local/idp/.env`; at first sign-in Keycloak makes the owner choose their own password and set up an authenticator app. No agent uses this account.
- `povu-test-buyer`, `povu-test-logistics`: synthetic users with password and TOTP seed in the env file, for automated checks only; they propose, never approve.
- POVU CONNECT single sign-on: `bash connect/idp/connect_oidc.sh` writes `connect/.local/synapse/oidc.yaml` (client `povu-connect`, PKCE, secret from the env file) and restarts Synapse. The app shows "Sign in with your POVU account"; Synapse creates the Matrix account from the IdP `sub` with the IdP username as localpart (existing password accounts are never taken over: `allow_existing_users: false`). Password sign-in stays on for the synthetic test users during coexistence. Check: `node connect/app/e2e/sso.mjs connect/.local/idp/.env`.
- Partner phone sign-in (customers/distributors, M53.S01.T003): `connect/scripts/init.sh` writes `.local/synapse/jwt.yaml` (Synapse `jwt_config`, HS256) and `CONNECT_JWT_SECRET` in `.local/.env`; give the ERP the same `CONNECT_JWT_SECRET` and add the CONNECT origin (e.g. `http://localhost:8448`) to the ERP's `BACKEND_CORS_ORIGINS`. The proxy forwards only `/erp-api/api/v1/portal-self/connect/otp/*` to `ERP_API_UPSTREAM` (default `host.docker.internal:8000`). The app's "Customer, distributor or supplier? Sign in with your phone" sends a 6-digit SMS code to the number staff have on the portal user and exchanges it for a 2-minute ERP-signed login (Matrix account `p-<portal user id>`, named from the ERP record). Check: `node connect/app/e2e/phone.mjs <erp log> "<phone>" "<name>"` against an ERP with `OTP_DEV_DELIVERY_MODE=true` (local SMS sink = ERP log).
- ERP connector (M53.S01.T003): Synapse's own port is published on `127.0.0.1:${CONNECT_ADMIN_PORT:-8449}` only, for the ERP's reconcilers (the public proxy keeps `/_synapse/admin` closed). `bash connect/scripts/connector.sh` creates or re-keys the admin account `povu-erp-connector` and writes `CONNECT_ADMIN_URL`/`CONNECT_ADMIN_TOKEN` to `.local/.env` (not printed); give the ERP the same two values. Live check against a disposable ERP database: `PYTHONPATH=backend DATABASE_URL=... python connect/scripts/erp_live_check.py` with the two values in the environment.
- ERP chat coexistence: set the ERP's `CONNECT_PUBLIC_URL` (e.g. `http://localhost:8448/`) when CONNECT goes live for a company; the ERP's own team Messages then stay readable and searchable as an archive but take no new messages, and point people to CONNECT. Clear it to go back.
- start-dev (file database, HTTP) is for this local gate. Production needs a database, TLS hostname, `start` mode and the owner's approval.

## Calls (M55.S01.T001)

Upstream, unmodified: Element Call (the widget inside the pinned Element Web image), LiveKit SFU (`livekit`) with its embedded TURN, and
Element's LiveKit token service (`lk-jwt`). First run: `bash connect/scripts/init_calls.sh` (adds `LIVEKIT_SECRET` to `.local/.env`), then
`docker compose ... up -d`.

- Synapse advertises the call service (`matrix_rtc.transports`, MSC4143) and has the MatrixRTC features on (room summary, delayed events,
  state_after); the `openid` resource lets the token service check that a caller is a user of this server. Still no federation listener.
- The token service finds the homeserver by its server name; inside the Docker network the internal-only `openid-proxy` answers for
  `connect.povu-demo.test:8448` with the OpenID user-info route only (local certificate, `LIVEKIT_INSECURE_SKIP_VERIFY_TLS` locally only).
- Browsers and the token service reach the SFU by one URL, `ws://livekit.localhost:8448/livekit/sfu` (`*.localhost` is loopback in
  browsers; network alias on the proxy). Media: UDP 50100-50120 and TCP 7881, TURN UDP 3478 (relay 50130-50150), loopback only locally.
- Rooms: every member may send the MatrixRTC membership (`org.matrix.msc3401.call.member` at power 0) in ERP business rooms (set and
  back-filled by the room reconciler) and in groups made in the app; direct chats give both people full power already.
- Known limitation: lk-jwt 0.10.0 runs standalone (not as an application service, which needs a newer Synapse), so it trusts this
  server's users but cannot check room membership; anyone with an account here could ask for a token to a call room whose Matrix
  room ID they know. Close it by upgrading Synapse and running lk-jwt as an application service before production.
- Production: public IP for LiveKit (`use_external_ip`), TURN over TLS on 443 with a real certificate, the real server name's
  certificate on the OpenID route, `wss://` URLs.
- In the app: `connect/app/src/Call.tsx` hosts the same Element Call widget (matrix-widget-api); chat header Voice/Video call,
  incoming-call bar, Calls tab.
- Check: `node connect/app/e2e/calls_element.mjs` (Element Web) and `node connect/app/e2e/calls_app.mjs` (the app; `CALLS_DM=1`
  encrypted direct chat, `CALLS_DESKTOP=1` desktop size); two browsers with fake camera/microphone, real Synapse + SFU.

## Production (not done here; owner approval needed)

- **server_name is permanent:** Matrix IDs are `@user:<server_name>`. The local test name is `connect.povu-demo.test`. Choose the production name (for example the company's own domain) before any production account exists; changing it later means new accounts and rooms.
- Put a TLS-terminating proxy in front (Caddy with a real certificate, or the company's). Keep `/_synapse/admin` internal. Set `public_baseurl` and the Element `base_url` to the HTTPS origin.
- Federation stays off unless the owner decides otherwise.

## Backup and restore

`bash connect/scripts/backup.sh [dir]` writes two files:
- a `pg_dump -Fc` of the Synapse database;
- a tarball of `connect/.local/synapse` (signing key, secrets, media).

The signing key and secrets are credentials, so store backups as privately as the server.

To restore:
1. Run `init.sh` and start `connect-db` only.
2. Run `pg_restore -U synapse -d synapse --clean` from the dump.
3. Untar the data into `connect/.local/`.
4. `up -d`.

Losing the signing key does not lose messages. It only changes the server's key for federation, which is off here.

## Update and rollback

1. Pick the new stable tags (for example `gh release list -R element-hq/synapse --exclude-pre-releases`). Read the upstream changelogs and upgrade notes. Synapse's `docs/upgrade.md` lists any database migrations that cannot be rolled back.
2. Update `UPSTREAM.lock.json` with the tag, commit, image digest (`docker pull` + `docker images --digests`) and source hash (`scripts/fetch_sources.sh` prints it). Update the matching image lines in `docker-compose.connect.yml`, and run `npm install matrix-js-sdk@<ver>` in `sdk-smoke/`.
3. Run a backup, then `up -d`, then the smoke test. Re-check any config key whose meaning changed.
4. To roll back, restore the old lock and compose lines and `up -d`. If the new Synapse already migrated the database, also restore the database from the backup taken in step 3.

Security fixes follow the same steps, prioritising the Synapse and Element advisories (GitHub Security Advisories of each repository).

## Licences and source offer

| Component | Licence | How we use it |
| --- | --- | --- |
| Synapse | AGPL-3.0-only (or Element commercial) | Unmodified upstream image |
| Element Web | AGPL-3.0-only or GPL-3.0-only (or Element commercial) | Unmodified upstream image, configured by `config.json` and POVU assets (M53.S01.T002) |
| Element Call | AGPL-3.0 (Element multi-licence) | Inside the Element Web image, unmodified; hosted by the app for calls |
| lk-jwt-service | AGPL-3.0 or Element commercial (check LICENSE at the tag) | Unmodified image, pinned digest |
| LiveKit server | Apache-2.0 | Unmodified image, pinned digest |
| POVU CONNECT app | AGPL-3.0-or-later | Our code (`connect/app`) |
| Compound web, design tokens | AGPL-3.0 (Element multi-licence) | npm dependency of the app |
| matrix-js-sdk, matrix-widget-api | Apache-2.0 | npm dependencies |
| PostgreSQL, Caddy | PostgreSQL, Apache-2.0 | Unmodified images |

- **Source offer:** we run the AGPL components unmodified. Their corresponding source is the pinned upstream tag, which `scripts/fetch_sources.sh` downloads and verifies against the recorded SHA-256. If POVU later patches Element or Synapse, the patch set goes in `connect/patches/`, and the source of the modified version must be offered to its users (for example a link in the app's About page).
- **ERP separation:** the ERP talks to Synapse only through the documented Matrix HTTP APIs and the SDK, as a separate program. No ERP code is linked into the AGPL components. Separate programs are not by themselves a guarantee for every licensing question; keep it that way and review before any patch.
- **Licence notices:** the upstream images keep their own licence files (Element shows them under its About and legal pages). Do not remove them when rebranding.
- **Paid services:** no paid service or licence is used.

The dependency inventory is in `sbom/`, generated by `npm sbom` for the SDK package plus the image digests in the lock file.
