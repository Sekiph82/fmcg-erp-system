# 20. Security, reliability and performance

## Purpose
Sign-in and two-factor authentication, single sign-on (OIDC and SAML), support access (audited impersonation), users, roles and permissions, companies, audit and system logs, the reliability console, and the performance position.

## Who can use it
- Everyone: **Security Settings** (`/dashboard/security`) for their own 2FA and "sign out on every device".
- Superusers only: single sign-on setup (`/dashboard/security/sso`, SSO and SAML configuration endpoints refuse everyone else), support access and notification defaults (`/dashboard/security/support-access`).
- Users, roles, permissions, companies, logs: guarded by the matching permission modules (`users`, `roles`, `company`, `audit`/logs). Permission codes have the form `module.action` (for example `finance.approve`, `logistics.edit`, `field.supervise`); approval-type actions need their own approve code.
- Impersonation needs the explicit right to "log in as another user"; see rules below.

## Screens
- `/dashboard/security`: Security Settings (2FA); sub-pages `monitor`, `sso`, `support-access`, `reliability` (Reliability console), `config-sandbox`, `warehouse-exports`.
- `/dashboard/users` (and a user detail page), `/dashboard/roles` (list with **+ Add Role**, status filter; role detail), `/dashboard/permissions`, `/dashboard/companies`.
- `/dashboard/logs` (filter by Module, Status SUCCESS / FAILED / PENDING, date range) with `logs/compliance` and `logs/retention`.
- `/dashboard/my-approvals`, `/dashboard/notification-center`, `/dashboard/help`, `/dashboard/admin`.

## Main tasks
**Turn on two-factor sign-in**: Security Settings -> set up an Authenticator app (TOTP), or SMS / e-mail code; keep the recovery codes (they can be regenerated). Disabling asks for the password. **2FA is mandatory for owner/admin roles and for any role with finance access**: disabling is refused ("2FA is mandatory for administrator and finance access"). Sign-in codes and recovery-code use are rate limited. A step-up check exists for sensitive actions.

**Sign out everywhere**: Security Settings -> sign out on every device (asks "Sign out this account on every device, including this one?").

**Single sign-on (superuser)**: `/dashboard/security/sso`.
1. OpenID Connect: name, issuer URL, client id, client secret (stored encrypted, never shown again), scopes, role mapping (one line per `idp-group=ERP role name`), break-glass usernames, Active, Enforce. Register the shown Redirect URI at the provider.
2. Enforcing is refused until at least one break-glass account is named ("Name at least one break-glass account before enforcing single sign-on."). Break-glass users may still use a password.
3. SAML 2.0 (SP): enter the IdP entity id, SSO URL and signing certificate (an expired or empty certificate is refused), attribute names and role mapping; give the shown SP metadata and ACS URL to the IdP. The status line shows OIDC and SAML as active, not configured, or SAML "not available" if the signing library is missing on the server.

**Support access (impersonation)**: a permitted user starts a session for another user with a reason of at least 10 characters and 1-60 minutes. Refused: acting while already impersonating, impersonating yourself or a superuser, or a target who holds rights you do not have. Sessions are listed and audited; end with **end**.

**Roles and company isolation**: assign permissions to roles, roles to users. Data is separated per company; a user sees only their own company's records. Self-service endpoints (my approvals, my field app, my ESS) check ownership instead of a module right.

**Reliability console** (`/dashboard/security/reliability`): lists failed and unknown-outcome work from connectors and background jobs by status. Replay runs once; an item with an unknown outcome is never re-sent until a person confirms what the provider received. A badge shows the provider traffic mode: Local simulated, Real provider or Off.

## Rules that refuse actions
- Every API route requires a signed-in user unless it is on the public list; modules without their own check fall back to a baseline module permission (read needs any right in the module, change needs a right other than view/export). Public routes (login, portal sign-in, public forms, SSO start) are rate limited; repeated failed logins lock the account out for a while.
- Support-access texts: "Give a reason (at least 10 characters), e.g. the support ticket."; "Superusers cannot be impersonated."; "You do not have the right to log in as another user."
- Approval actions (approve, reject, post, pay, void) need an approve-type permission, and for money and payroll the maker cannot approve their own record (see guides 17 and 18).

## Performance position
- Owner decision of 2026-11-29: on the shared development machine the acceptance threshold is 25 users, p95 at most 1.5 s (reports at most 2.5 s), 0 errors.
- The production budgets in `docs/PERFORMANCE_BUDGETS.md` remain the target and **must be measured on the real production server before go-live**; go-live is blocked until then.
- Health probe: `GET /api/v1/health` returns `{"status":"ok"}`.

## Simulator vs live
- SAML and OIDC are proven only against a local identity-provider simulator; connecting your real IdP (Entra, Okta, Google and similar) is activation only and needs its certificate/credentials. SAML needs the python3-saml and xmlsec libraries installed on the server.
- SMS and e-mail 2FA codes need the configured SMS/e-mail provider; TOTP needs none.
- Provider traffic (M-Pesa, e-mail, ads, AI, carriers) runs against local simulators unless the installation is set to live; the Reliability console badge shows which mode is in force.
- Dependency audits, backup/restore rehearsals and the load benchmark are engineering procedures, not screens in the app.
