"""Server perf kit: synthetic field / factory / HQ users for perf/profile_driver.py (disposable m52_* database only).

    python perf/seed_field_reps.py --dsn postgresql://<owner>@<host>:<port>/m52_perf --tokens-out /path/tokens.json \
        [--field 300] [--factory 50] [--hq 10] [--stops-min 15] [--stops-max 25]

Run with the backend environment loaded (DATABASE_URL etc., as for perf/mint_token.py): the seed itself runs set-based SQL
as the database OWNER (--dsn), the tokens are minted through the application (issue_auth_token_pair on settings.DATABASE_URL).
Both must name a database whose name starts with m52_, otherwise the script refuses.

Idempotent: re-running adds missing users/reps/routes/stops/targets and never duplicates them.
* field   perf_field_0001..  role-less staff login + SalesRep (user_id link, as field_app._my_rep needs) + one active
          SalesRoute assigned to it with 15-25 RouteStops over perf-seeded customers (PERF-C*) + a DailyTarget for today.
          That is exactly what /field/me, /field/today, /field/catalog, /field/visits and /field/orders read.
* factory perf_factory_0001..  seeded roles, in turn production_supervisor / quality_officer / warehouse_operator.
* hq      perf_hq_0001..       seeded roles, in turn cfo / ceo (finance rights: these need TOTP, enrolled like mint_token.py).
Synthetic POVU home-care data only (perf customers are 'Perf Retail Outlet N'; e-mail @povu-demo.test).
The tokens file (JSON, mode 600) is never printed; it holds one access token per user (8 h lifetime).
"""
import argparse, asyncio, json, os, secrets, sys
from datetime import date

import asyncpg

FACTORY_PERSONAS = ("production_supervisor", "quality_officer", "warehouse_operator")
HQ_PERSONAS = ("cfo", "ceo")
VEHICLES = ("MOTORBIKE", "FOOT", "MOTORBIKE", "VAN")   # mostly moto riders and walkers, some vans
REGIONS = ("Nairobi", "Mombasa", "Kisumu", "Nakuru", "Eldoret")


def plan_users(n_field: int, n_factory: int, n_hq: int) -> list[dict]:
    """[{username, klass, persona}] in a fixed order (the driver hands tokens out in this order, so the first factory users
    cover every factory persona)."""
    out = [{"username": f"perf_field_{i:04d}", "klass": "field", "persona": "field_rep"} for i in range(1, n_field + 1)]
    out += [{"username": f"perf_factory_{i:04d}", "klass": "factory", "persona": FACTORY_PERSONAS[(i - 1) % len(FACTORY_PERSONAS)]}
            for i in range(1, n_factory + 1)]
    out += [{"username": f"perf_hq_{i:04d}", "klass": "hq", "persona": HQ_PERSONAS[(i - 1) % len(HQ_PERSONAS)]} for i in range(1, n_hq + 1)]
    return out


def db_name(url: str) -> str:
    return url.split("?", 1)[0].rsplit("/", 1)[-1]


def write_private(path: str, data: dict) -> None:
    """Create/overwrite the file with mode 600 before any secret is written into it."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.chmod(path, 0o600)


async def seed(dsn: str, users: list[dict], pw_hash: str, stops_min: int, stops_max: int) -> dict:
    con = await asyncpg.connect(dsn)
    try:
        assert (await con.fetchval("select current_database()")).startswith("m52_"), "refusing: not a disposable m52_* database"
        n_cust = await con.fetchval("select count(*) from customers where code like 'PERF-C%' and is_active")
        if not n_cust:
            raise SystemExit("no perf customers (PERF-C*): run perf/seed_synthetic.py first")
        async with con.transaction():
            await con.execute(
                """INSERT INTO users (id,email,username,full_name,hashed_password,is_active,is_superuser,must_change_password)
                   SELECT gen_random_uuid(), u||'@povu-demo.test', u, f, $3, true, false, false
                   FROM unnest($1::text[], $2::text[]) AS t(u, f) ON CONFLICT DO NOTHING""",
                [u["username"] for u in users],
                [u["username"].replace("perf_", "Perf ").replace("_", " ").title() for u in users], pw_hash)
            await con.execute("UPDATE users SET is_active=true, is_superuser=false, must_change_password=false WHERE username = ANY($1::text[])",
                              [u["username"] for u in users])
            # roles: exactly the persona role, valid in every company (company_id NULL, as seed_personas.upsert_user does)
            await con.execute("DELETE FROM user_role WHERE user_id IN (SELECT id FROM users WHERE username = ANY($1::text[]))",
                              [u["username"] for u in users])
            staff = [u for u in users if u["klass"] != "field"]
            if staff:
                missing = set(u["persona"] for u in staff) - set(await con.fetchval(
                    "select array_agg(name) from roles where name = ANY($1::text[]) and is_active", list({u["persona"] for u in staff})) or [])
                if missing:
                    raise SystemExit(f"roles missing in this database: {sorted(missing)}")
                await con.execute(
                    """INSERT INTO user_role (user_id, role_id, company_id)
                       SELECT u.id, r.id, NULL FROM unnest($1::text[], $2::text[]) AS t(un, rn)
                       JOIN users u ON u.username = t.un JOIN roles r ON r.name = t.rn""",
                    [u["username"] for u in staff], [u["persona"] for u in staff])
            field = [u for u in users if u["klass"] == "field"]
            if field:
                idx = [int(u["username"].rsplit("_", 1)[1]) for u in field]
                await con.execute(
                    """INSERT INTO sales_reps (id,user_id,code,name,phone,region,vehicle_type,is_active)
                       SELECT gen_random_uuid(), u.id, 'PERF-REP-'||lpad(i::text,4,'0'), u.full_name, '+2547'||lpad((80000000+i)::text,8,'0'),
                              ($2::text[])[1+i%array_length($2::text[],1)], (($3::text[])[1+i%array_length($3::text[],1)])::fieldsales_vehicletype, true
                       FROM unnest($1::int[]) i JOIN users u ON u.username = 'perf_field_'||lpad(i::text,4,'0') ON CONFLICT DO NOTHING""",
                    idx, list(REGIONS), list(VEHICLES))
                await con.execute(   # re-link if the rep row pre-existed (field_app._my_rep: SalesRep.user_id == user.id, is_active)
                    """UPDATE sales_reps r SET user_id = u.id, is_active = true FROM users u
                       WHERE r.code LIKE 'PERF-REP-%' AND u.username = 'perf_field_'||substr(r.code, 10)""")
                await con.execute(
                    """INSERT INTO sales_routes (id,code,name,region,assigned_rep_id,is_active)
                       SELECT gen_random_uuid(), 'PERF-RT-'||substr(r.code,10), 'Perf route '||substr(r.code,10), r.region, r.id, true
                       FROM sales_reps r WHERE r.code = ANY($1::text[]) ON CONFLICT DO NOTHING""",
                    [f"PERF-REP-{i:04d}" for i in idx])
                await con.execute(
                    """UPDATE sales_routes rt SET assigned_rep_id = r.id, is_active = true FROM sales_reps r
                       WHERE rt.code LIKE 'PERF-RT-%' AND r.code = 'PERF-REP-'||substr(rt.code, 9)""")
                # 15-25 stops per route over a disjoint block of perf customers (wraps when there are fewer customers than needed);
                # only routes that have no stops yet, so a re-run keeps the existing ones
                span = stops_max - stops_min + 1
                await con.execute(
                    f"""WITH c AS (SELECT id, row_number() OVER (ORDER BY code) rn FROM customers WHERE code LIKE 'PERF-C%' AND is_active),
                            r AS (SELECT id, substr(code, 9)::int AS i FROM sales_routes rt WHERE code = ANY($1::text[])
                                  AND NOT EXISTS (SELECT 1 FROM route_stops s WHERE s.route_id = rt.id))
                        INSERT INTO route_stops (id, route_id, customer_id, stop_sequence)
                        SELECT gen_random_uuid(), r.id, c.id, s.s
                        FROM r CROSS JOIN LATERAL generate_series(1, {stops_min} + (r.i * 7) % {span}) AS s(s)
                        JOIN c ON c.rn = ((r.i - 1) * {stops_max} + s.s - 1) % {n_cust} + 1""",
                    [f"PERF-RT-{i:04d}" for i in idx])
                await con.execute(
                    """INSERT INTO daily_targets (id, rep_id, route_id, target_date, target_amount, target_orders, currency)
                       SELECT gen_random_uuid(), r.id, rt.id, $2::date, 20000 + (substr(r.code,10)::int % 10) * 5000, 10, 'KES'
                       FROM sales_reps r JOIN sales_routes rt ON rt.assigned_rep_id = r.id
                       WHERE r.code = ANY($1::text[])
                         AND NOT EXISTS (SELECT 1 FROM daily_targets d WHERE d.rep_id = r.id AND d.target_date = $2::date)""",
                    [f"PERF-REP-{i:04d}" for i in idx], date.today())
        return {"users": await con.fetchval("select count(*) from users where username like 'perf\\_%'"),
                "reps": await con.fetchval("select count(*) from sales_reps where code like 'PERF-REP-%' and user_id is not null"),
                "routes": await con.fetchval("select count(*) from sales_routes where code like 'PERF-RT-%'"),
                "stops": await con.fetchval("select count(*) from route_stops s join sales_routes r on r.id=s.route_id where r.code like 'PERF-RT-%'"),
                "targets_today": await con.fetchval("select count(*) from daily_targets d join sales_reps r on r.id=d.rep_id "
                                                    "where r.code like 'PERF-REP-%' and d.target_date = $1", date.today())}
    finally:
        await con.close()


async def mint(users: list[dict]) -> list[dict]:
    """One access token per user, the same way perf/mint_token.py does it (TOTP enrolled only where the 2FA policy requires it)."""
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.two_factor import TwoFAMethod, User2FASettings
    from app.models.user import User
    from app.services.auth_2fa_policy import requires_privileged_2fa
    from app.services.auth_refresh_tokens import issue_auth_token_pair

    out = []
    async with AsyncSessionLocal() as db:
        ids = dict((await db.execute(select(User.username, User.id).where(User.username.in_([u["username"] for u in users])))).all())
        for n, u in enumerate(users, 1):
            uid = ids[u["username"]]
            if await requires_privileged_2fa(db, uid):   # privileged users must have TOTP enabled to pass get_current_user
                row = (await db.execute(select(User2FASettings).where(User2FASettings.user_id == uid))).scalar_one_or_none()
                if not row:
                    row = User2FASettings(user_id=uid); db.add(row)
                row.is_enabled, row.method, row.secret_key = True, TwoFAMethod.TOTP, "JBSWY3DPEHPK3PXP"   # RFC example secret, disposable DB only
                await db.flush()
            pair = await issue_auth_token_pair(db, uid)
            out.append({**u, "token": pair.access_token})
            if n % 50 == 0:
                await db.commit()
        await db.commit()
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", required=True, help="owner DSN of the disposable m52_* database (plain postgresql://)")
    ap.add_argument("--field", type=int, default=300); ap.add_argument("--factory", type=int, default=50); ap.add_argument("--hq", type=int, default=10)
    ap.add_argument("--stops-min", type=int, default=15); ap.add_argument("--stops-max", type=int, default=25)
    ap.add_argument("--tokens-out", help="tokens JSON file (mode 600); omit to seed only")
    a = ap.parse_args()
    if not db_name(a.dsn).startswith("m52_"):
        raise SystemExit("refusing: --dsn does not name a disposable m52_* database")
    if not 1 <= a.stops_min <= a.stops_max:
        raise SystemExit("need 1 <= --stops-min <= --stops-max")
    from app.core.config import settings
    if not db_name(settings.DATABASE_URL).startswith("m52_"):
        raise SystemExit("refusing: DATABASE_URL does not name a disposable m52_* database")
    from app.core.security import hash_password
    users = plan_users(a.field, a.factory, a.hq)
    # nobody signs in with a password (tokens are minted); the hash is of a random secret that is thrown away
    counts = await seed(a.dsn.replace("postgresql+asyncpg://", "postgresql://"), users, hash_password(secrets.token_urlsafe(32)),
                        a.stops_min, a.stops_max)
    print("seeded:", json.dumps(counts), flush=True)
    if a.tokens_out:
        tokens = await mint(users)
        write_private(a.tokens_out, {"database": db_name(a.dsn), "minted": date.today().isoformat(), "users": tokens})
        by = {}
        for t in tokens:
            by[t["klass"]] = by.get(t["klass"], 0) + 1
        print(f"tokens written for {json.dumps(by)} (file mode 600, contents not shown)", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
