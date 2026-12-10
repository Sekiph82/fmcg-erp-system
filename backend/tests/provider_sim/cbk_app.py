"""Local stand-in for the Central Bank of Kenya home page (synthetic, local only).

The backend reads the "Daily KES Exchange Rates" box of https://www.centralbank.go.ke/ (app/services/cbk_rates.py). Under
PROVIDER_EGRESS=local that host is blocked, so the walkthrough points CBK_RATES_URL at this app, mounted by
scripts/m52_walk_sims.py at /cbk. The posted date is today; the rates are invented round numbers.
"""
from __future__ import annotations

from datetime import date

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

RATES = {"US DOLLAR": "129.2500", "STG POUND": "163.4000", "EURO": "140.9000"}


def create_cbk_app() -> FastAPI:
    app = FastAPI(title="POVU CBK home page simulator (synthetic, local only)")

    @app.get("/", response_class=HTMLResponse)
    async def home():
        rows = "".join(f"<tr><td><small>{n}</small></td><td>{v}</td></tr>" for n, v in RATES.items())
        return (f"<html><body><h1>Central Bank (simulated)</h1><div>Daily KES Exchange Rates<br>Posted On: {date.today():%d-%m-%Y}"
                f"<table>{rows}</table></div></body></html>")

    return app
