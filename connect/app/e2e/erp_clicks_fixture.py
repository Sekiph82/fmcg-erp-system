"""Synthetic POVU data for erp_clicks.mjs on a DISPOSABLE database (DATABASE_URL): a staff member with partner-access rights and
TOTP 2FA, a team channel with one old message (the ERP Messages archive), and an active portal account with one BUYER on a phone.
Writes the staff login + TOTP seed to $CLICKS_SECRETS (never printed); prints <portal account id> <portal user hex> <suffix>."""
import asyncio
import json
import os
import uuid


async def main():
    import pyotp
    from sqlalchemy import select

    from app.core.security import hash_password
    from app.db.session import AsyncSessionLocal
    from app.models.company import Company, UserCompanyAccess
    from app.models.messaging import ChannelMember, ChannelMessage, ChannelType, ChatChannel, MemberRole
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.role import Permission, Role
    from app.models.two_factor import TwoFAMethod, User2FASettings
    from app.models.user import User
    s = uuid.uuid4().hex[:6]
    pw, seed = uuid.uuid4().hex, pyotp.random_base32(32)
    async with AsyncSessionLocal() as db:
        co = (await db.execute(select(Company).order_by(Company.is_default.desc(), Company.created_at).limit(1))).scalar_one()
        perms = []
        for code in ("partner_portal.manage_access", "sales.view", "sales.edit", "sales.create", "hr.view"):   # hr.view: the Messages tab of Communication
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            if p is None:
                p = Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
                db.add(p)
            perms.append(p)
        role = Role(name=f"clicks-partner-{s}", description="synthetic M53 partner access manager", permissions=perms)
        staff = User(email=f"clicks-{s}@example.com", username=f"clicks{s}", full_name="Neema Partner Desk",
                     hashed_password=hash_password(pw), is_active=True, roles=[role])
        db.add_all([role, staff])
        await db.flush()
        db.add_all([UserCompanyAccess(user_id=staff.id, company_id=co.id, is_default=True),
                    User2FASettings(user_id=staff.id, is_enabled=True, method=TwoFAMethod.TOTP, secret_key=seed)])
        ch = ChatChannel(name="POVU depot Nairobi", slug=f"povu-depot-{s}", channel_type=ChannelType.TEAM, created_by_id=staff.id)
        db.add(ch)
        await db.flush()
        db.add_all([ChannelMember(channel_id=ch.id, user_id=staff.id, role=MemberRole.ADMIN),
                    ChannelMessage(channel_id=ch.id, sender_id=staff.id, body="POVU Safi 500 ml restock arrived at the depot.")])
        acc = PortalAccount(account_code=f"PA-CLK-{s}", account_type=PortalAccountType.CUSTOMER, portal_status=PortalAccountStatus.ACTIVE,
                            can_view_prices=True, preferred_language="en")
        db.add(acc)
        await db.flush()
        u = PortalUser(portal_account_id=acc.id, full_name="Amina Achieng", email=f"amina-clk-{s}@example.com", phone="+254 700 100 200",
                       password_hash=hash_password(uuid.uuid4().hex), role_type=PortalUserRole.BUYER, is_active=True)
        db.add(u)
        await db.commit()
        out = (str(acc.id), u.id.hex, s)
    with open(os.environ["CLICKS_SECRETS"], "w", encoding="utf-8") as f:
        json.dump({"username": f"clicks{s}", "password": pw, "totp": seed}, f)
    print(*out)


async def phone(hexid: str):
    from app.db.session import AsyncSessionLocal
    from app.models.portal import PortalUser
    async with AsyncSessionLocal() as db:
        print((await db.get(PortalUser, uuid.UUID(hexid))).phone)


if __name__ == "__main__":
    import sys
    asyncio.run(phone(sys.argv[2]) if sys.argv[1:2] == ["phone"] else main())
