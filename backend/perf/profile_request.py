"""M52 timed breakdown of one authenticated request (in-process ASGI, real DB, no network).
M52_TOKEN=... PYTHONPATH=.:<dir with pyinstrument> python perf/profile_request.py [path] [--tree]
Prints (a) wall time per request class: /health (middleware only), unauthenticated 401 (middleware+routing+auth reject),
authenticated list; (b) component timings by perf_counter around the real functions (JWT decode, user+permissions load,
2FA policy check, commit); (c) a pyinstrument call tree summary for N authenticated requests."""
import asyncio, os, sys, time, statistics
import httpx

path = next((a for a in sys.argv[1:] if a.startswith("/")), "/api/v1/inventory/stock?limit=50")


def med(xs): return round(statistics.median(xs) * 1000, 2)


async def main():
    from app.main import app
    from app.core import deps
    tok = os.environ["M52_TOKEN"]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", headers={"Cookie": "erp_access_token=" + tok}) as c:
        async def timed(p, headers=None, n=30):
            ts = []
            for i in range(n + 3):
                t = time.perf_counter(); r = await c.get(p, headers=headers); ts.append(time.perf_counter() - t)
            return med(ts[3:]), r.status_code
        print("health (middleware stack only):", await timed("/health"))
        c.headers.pop("Cookie"); print("unauth 401 on the same path (+routing +auth reject):", await timed(path)); c.headers["Cookie"] = "erp_access_token=" + tok
        print("authenticated", path, ":", await timed(path))
        # component timings (wrap the real functions)
        acc = {}
        def wrap(mod, name, label):
            f = getattr(mod, name)
            async def w(*a, **k):
                t = time.perf_counter()
                try: return await f(*a, **k)
                finally: acc.setdefault(label, []).append(time.perf_counter() - t)
            setattr(mod, name, w)
        import app.services.auth_2fa_policy as pol
        import app.services.auth_refresh_tokens as art
        wrap(art, "touch_refresh_family_activity", "  session touch (UPDATE+COMMIT)")
        wrap(pol, "requires_privileged_2fa", "  2FA-policy query")
        import app.core.security as sec
        f0 = sec.decode_access_token
        def dec(*a, **k):
            t = time.perf_counter()
            try: return f0(*a, **k)
            finally: acc.setdefault("  JWT decode", []).append(time.perf_counter() - t)
        sec.decode_access_token = dec
        if hasattr(deps, "decode_access_token"): deps.decode_access_token = dec
        for _ in range(33): await c.get(path)
        for k, v in acc.items(): print(f"{k}: median {med(v[3:])} ms (n={len(v)-3})")
        if "--tree" in sys.argv:
            from pyinstrument import Profiler
            p = Profiler(interval=0.0005); p.start()
            for _ in range(30): await c.get(path)
            p.stop(); print(p.output_text(unicode=False, color=False, show_all=False, timeline=False)[:6000])
asyncio.run(main())
