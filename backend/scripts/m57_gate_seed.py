"""TEST ONLY (M57 three-app rehearsal, not the S04 gate): wire a disposable ERP database to the stand-in IdP
(tests/provider_sim/gate_idp_app.py) and give FormuLab what its rehearsal needs. Synthetic POVU data only.

Writes the IdP config (client secrets) to GATE_IDP_CONFIG, which must be OUTSIDE every repository; secrets are made once and never printed.
Creates in DATABASE_URL (after seed_personas.py): the active OIDC SSO config (issuer = the stand-in IdP), service account formulab-server
(feed.read, commands.write, artifacts.write, formula_release.import) and its PackLab twin, IdP links + one registered FormuLab device for
m52_production_manager (approver) and m52_procurement_manager (buyer), and active crosswalks for the POVU dish soap and its two surfactants.
Prints only non-secret ids. Re-running keeps existing rows and secrets.

    GATE_IDP_CONFIG=C:/Users/<you>/povu-gate/gate_idp.json GATE_IDP_ISSUER=http://127.0.0.1:9450 \
      DATABASE_URL=postgresql://...:25432/m57_gate python backend/scripts/m57_gate_seed.py
"""
import asyncio
import json
import os
import secrets
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ISSUER = os.environ.get("GATE_IDP_ISSUER", "http://127.0.0.1:9450").rstrip("/")
USERS = {"m52_production_manager": "approver", "m52_procurement_officer": "buyer"}   # buyer holds procurement.create (price proposals)
# GATE_USERS='{"<erp username>": "<login hint>"}' replaces USERS; with a real IdP, pre-fill users.<hint>.sub in GATE_IDP_CONFIG
USERS = json.loads(os.environ["GATE_USERS"]) if os.environ.get("GATE_USERS") else USERS
# GATE_NEW_USERS='{"<erp username>": {"roles": ["<ERP role>"], "full_name": "...", "email": "..."}}': ERP users the seed creates
# and keeps at least these (least-privilege) roles
NEW_USERS = json.loads(os.environ.get("GATE_NEW_USERS") or "{}")
# GATE_NEW_ROLES='{"<role>": ["<module>.<action>", ...]}': gate-only roles the seed creates when missing (e.g. a synthetic QC proposer
# with quality.create but never quality.approve)
NEW_ROLES = json.loads(os.environ.get("GATE_NEW_ROLES") or "{}")
CROSSWALKS = [("product", "M52-DS-750", "FL-POVU-DS-750"), ("material", "M52-MAT-SLES", "FL-POVU-SLES-70"),
              ("material", "M52-MAT-LABSA", "FL-POVU-LABSA-96"), ("material", "M52-MAT-WATER", "FL-POVU-WATER"),
              ("material", "M52-MAT-NAOH50", "FL-POVU-NAOH-50"), ("material", "M52-MAT-NACL", "FL-POVU-NACL"),
              ("material", "M52-MAT-FRAG-LEMON", "FL-POVU-FRAG-LEMON"), ("material", "M52-MAT-PRES-MIT", "FL-POVU-PRES-MIT")]
NEW_MATERIALS = {"M52-MAT-WATER": "POVU demineralised water", "M52-MAT-NAOH50": "POVU sodium hydroxide 50%",
                 "M52-MAT-NACL": "POVU sodium chloride", "M52-MAT-FRAG-LEMON": "POVU lemon fragrance",
                 "M52-MAT-PRES-MIT": "POVU preservative (MIT-based)"}   # lines of the POVU dish soap release (rehearsal)
FL_SCOPES = ["feed.read", "commands.write", "artifacts.write", "formula_release.import"]
PL_SCOPES = ["feed.read", "commands.write", "artifacts.write", "packaging_release.import", "load_plan.solve"]


def idp_config(path: Path) -> dict:
    root = Path(__file__).resolve().parents[2]
    if root in path.resolve().parents:
        raise SystemExit("GATE_IDP_CONFIG must be outside the repository (it holds client secrets)")
    cfg = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    cfg["issuer"] = ISSUER
    cl = cfg.setdefault("clients", {})
    for cid, scopes in (("formulab-server", FL_SCOPES), ("packlab-server", PL_SCOPES)):
        cl.setdefault(cid, {"secret": secrets.token_urlsafe(32)})
        cl[cid].update({"audience": "povu-erp-api", "audiences": ["povu-erp-api", cid], "scopes": scopes})
    for cid in ("formulab-desktop", "packlab-desktop"):
        cl.setdefault(cid, {"secret": None, "redirect_uris": ["http://127.0.0.1:53682/callback", "http://localhost:53682/callback"]})
        cl[cid].update({"audience": "povu-erp-api", "audiences": ["povu-erp-api", cid.replace("desktop", "server")], "scopes": ["openid"]})
    us = cfg.setdefault("users", {})
    for username, hint in USERS.items():
        us.setdefault(hint, {"sub": str(uuid.uuid4()), "name": f"POVU {hint}"})
        us[hint].update(erp_username=username, email=f"{username}@povu-demo.example.com")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    return cfg


async def main() -> None:
    from sqlalchemy import select, text

    from app.db.session import AsyncSessionLocal
    from app.models.company import UserCompanyAccess
    from app.models.ecosystem_identity import IdentityDevice, IdentityLink, ServiceAccount
    from app.models.ecosystem_sync import EcosystemCrosswalk
    from app.models.identity import SSOConfig
    from app.models.master import Material, MaterialType, Product
    from app.models.user import User

    cfg = idp_config(Path(os.environ["GATE_IDP_CONFIG"]))
    out = {"issuer": ISSUER, "audience": "povu-erp-api"}
    async with AsyncSessionLocal() as db:
        owner = (await db.execute(select(User).where(User.username == "m52_owner"))).scalars().one()
        company = (await db.execute(select(UserCompanyAccess.company_id).where(UserCompanyAccess.user_id == owner.id))).scalars().first()
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company)})
        out["company_id"] = str(company)
        sso = (await db.execute(select(SSOConfig))).scalars().first() or SSOConfig(company_id=company, name="POVU stand-in IdP (rehearsal)")
        sso.protocol, sso.issuer, sso.client_id, sso.active = "OIDC", ISSUER, "erp-web", True
        sso.scopes = "openid email profile"
        if os.environ.get("GATE_ERP_WEB_SECRET"):   # a real IdP (Keycloak): ERP web sign-in uses the confidential client erp-web
            from app.services.sso_service import encrypt
            sso.client_secret = encrypt(os.environ["GATE_ERP_WEB_SECRET"])
        db.add(sso)
        for cid, app_, scopes in (("formulab-server", "formulab", FL_SCOPES), ("packlab-server", "packlab", PL_SCOPES)):
            sa = (await db.execute(select(ServiceAccount).where(ServiceAccount.client_id == cid))).scalar_one_or_none()
            if sa is None:
                db.add(ServiceAccount(name=f"{app_} server (rehearsal)", client_id=cid, app=app_, company_id=company, scopes=scopes,
                                      created_by=owner.id))
        for rn, perms in NEW_ROLES.items():
            if not (await db.execute(text("SELECT 1 FROM roles WHERE name = :r"), {"r": rn})).scalar():
                await db.execute(text("INSERT INTO roles (id, name, description, is_system_role, is_active, created_at, updated_at) "
                                      "VALUES (gen_random_uuid(), :r, 'Gate rehearsal role (synthetic)', false, true, now(), now())"), {"r": rn})
                await db.execute(text("INSERT INTO role_permission (role_id, permission_id) SELECT r.id, p.id FROM roles r, permissions p "
                                      "WHERE r.name = :r AND p.module || '.' || p.action = ANY(:p)"), {"r": rn, "p": perms})
        out["users"] = {}
        for hint, u in cfg["users"].items():
            user = (await db.execute(select(User).where(User.username == u["erp_username"]))).scalars().one_or_none()
            if user is None and u["erp_username"] in NEW_USERS:   # a real person's gate account: SSO sign-in only, unusable password
                from app.core.security import hash_password
                spec = NEW_USERS[u["erp_username"]]
                user = User(username=u["erp_username"], email=spec["email"], full_name=spec["full_name"],
                            hashed_password=hash_password(secrets.token_urlsafe(32)))
                db.add(user)
                await db.flush()
                db.add(UserCompanyAccess(user_id=user.id, company_id=company, is_default=True))
            elif user is None:
                raise SystemExit(f"ERP user {u['erp_username']} not found")
            if u["erp_username"] in NEW_USERS:
                user.email = NEW_USERS[u["erp_username"]]["email"]
                have = set((await db.execute(text("SELECT r.name FROM roles r JOIN user_role ur ON ur.role_id = r.id WHERE ur.user_id = :u"),
                                             {"u": user.id})).scalars())
                for rn in NEW_USERS[u["erp_username"]]["roles"]:
                    if rn not in have:
                        await db.execute(text("INSERT INTO user_role (user_id, role_id) SELECT :u, id FROM roles WHERE name = :r"),
                                         {"u": user.id, "r": rn})
            elif os.environ.get("GATE_USER_EMAIL_DOMAIN"):   # ERP web SSO matches the IdP's verified e-mail <hint>@<domain>
                user.email = f"{hint}@{os.environ['GATE_USER_EMAIL_DOMAIN']}"
            link = (await db.execute(select(IdentityLink).where(IdentityLink.issuer == ISSUER, IdentityLink.subject == u["sub"]))).scalar_one_or_none()
            if link is None:
                db.add(IdentityLink(user_id=user.id, issuer=ISSUER, subject=u["sub"]))
            elif link.user_id != user.id:   # the hint moved to another ERP user: the subject follows it
                link.user_id = user.id
            dev = (await db.execute(select(IdentityDevice).where(IdentityDevice.user_id == user.id, IdentityDevice.app == "formulab"))).scalars().first()
            if dev is None:
                dev = IdentityDevice(user_id=user.id, app="formulab", name=f"FormuLab rehearsal PC ({hint})")
                db.add(dev)
                await db.flush()
            out["users"][hint] = {"erp_username": u["erp_username"], "login_hint": hint, "subject": u["sub"], "formulab_device_id": str(dev.id)}
        # synthetic supplier with a current LABSA price, for supplier_price.propose (+ expected_version) from FormuLab
        from datetime import date
        from decimal import Decimal
        from app.models.master import Supplier
        from app.models.procurement_suggestion import SupplierItemPrice
        await db.execute(text("UPDATE products SET category = 'HOUSEHOLD' WHERE sku LIKE 'M52-%'"))   # detergents, not food
        sup = (await db.execute(select(Supplier).where(Supplier.code == "M52-SUP-01"))).scalars().first()
        if sup is None:
            sup = Supplier(code="M52-SUP-01", name="POVU Demo Chemicals Supplier", city="Nairobi", country="Kenya",
                           email="supply@povu-demo.example.com")
            db.add(sup)
            await db.flush()
        labsa = (await db.execute(select(Material).where(Material.code == "M52-MAT-LABSA"))).scalars().one()
        sp = (await db.execute(select(SupplierItemPrice).where(SupplierItemPrice.supplier_id == sup.id,
                                                               SupplierItemPrice.material_id == labsa.id))).scalars().first()
        if sp is None:
            sp = SupplierItemPrice(supplier_id=sup.id, material_id=labsa.id, unit_price=Decimal("185.5"), currency="KES",
                                   moq=Decimal("200"), uom="KG", lead_time_days=14, valid_from=date.today())
            db.add(sp)
            await db.flush()
        out["supplier"] = {"erp_id": str(sup.id), "code": sup.code, "labsa_price_id": str(sp.id)}
        out["crosswalks"] = []
        for entity, code, ext in CROSSWALKS:
            model, col = (Product, Product.sku) if entity == "product" else (Material, Material.code)
            row = (await db.execute(select(model).where(col == code))).scalars().one_or_none()
            if row is None and code in NEW_MATERIALS:
                row = Material(code=code, name=NEW_MATERIALS[code], material_type=MaterialType.RAW)
                db.add(row)
                await db.flush()
            if (await db.execute(select(EcosystemCrosswalk).where(EcosystemCrosswalk.system == "formulab",
                                                                  EcosystemCrosswalk.external_id == ext))).scalar_one_or_none() is None:
                db.add(EcosystemCrosswalk(id=uuid.uuid4(), entity=entity, erp_id=row.id, erp_code=code, system="formulab",
                                          external_id=ext, status="active", linked_by=owner.id))
            out["crosswalks"].append({"entity": entity, "erp_id": str(row.id), "erp_code": code, "formulab_external_id": ext})
        # PackLab end-to-end packaging item (a packaging release references a PACKAGING material by id and code)
        case = (await db.execute(select(Material).where(Material.code == "PL-E2E-CASE-24"))).scalars().one_or_none()
        if case is None:
            case = Material(code="PL-E2E-CASE-24", name="POVU shipper case, 24 units", material_type=MaterialType.PACKAGING)
            db.add(case)
            await db.flush()
        out["packaging_item"] = {"erp_id": str(case.id), "code": case.code}
        await db.commit()
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
