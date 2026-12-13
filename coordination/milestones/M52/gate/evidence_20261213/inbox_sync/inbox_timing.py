import os, time, json, asyncio, httpx
B = "http://localhost:8262"
async def main():
    async with httpx.AsyncClient(base_url=B, timeout=120) as c:
        r = await c.post("/api/v1/auth/login", json={"username": "m52_sales_manager", "password": os.environ["M52_PERSONA_PASSWORD"]})
        if r.status_code != 200:
            r = await c.post("/api/v1/auth/login", data={"username": "m52_sales_manager", "password": os.environ["M52_PERSONA_PASSWORD"]})
        print("login", r.status_code)
        tok = r.json().get("access_token")
        h = {"Authorization": f"Bearer {tok}"}
        for i in range(3):
            t0 = time.time(); r = await c.get("/api/v1/crm/inbox?view=all", headers=h); print("seq", r.status_code, round(time.time()-t0, 2), len(r.json().get("items", [])))
        async def one():
            t0 = time.time(); r = await c.get("/api/v1/crm/inbox?view=all", headers=h); return r.status_code, round(time.time()-t0, 2)
        t0 = time.time(); res = await asyncio.gather(*[one() for _ in range(7)]); print("7 concurrent", res, "wall", round(time.time()-t0, 2))
asyncio.run(main())
