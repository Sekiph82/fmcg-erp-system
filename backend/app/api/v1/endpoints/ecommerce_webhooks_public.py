"""M60 web-shop webhooks (no login; allow-listed in PUBLIC_ROUTES). Prefix /api/v1/public/ecommerce.

Every request is authenticated by the platform's own signature over the raw body (Shopify X-Shopify-Hmac-Sha256, WooCommerce
X-WC-Webhook-Signature); an unset secret rejects everything. The company on a multi-company server comes from the ?t= token in the
URL we gave the platform (public_resolver). Reconcile is idempotent, so redelivery is harmless; a non-2xx answer makes the platform retry.
  POST /shopify/webhook      topics orders/cancelled, orders/updated, orders/edited, refunds/create
  POST /woocommerce/webhook  topics order.updated, order.deleted, order.restored (order.created is imported by the sync)
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import rate_limit as rl
from app.core.config import settings
from app.core.deps import get_db

router = APIRouter(dependencies=[Depends(rl.limit_dep("payment_cb", 3000))])
SHOPIFY_TOPICS = {"orders/cancelled", "orders/updated", "orders/edited", "refunds/create"}


def _no(status: int, msg: str) -> JSONResponse:
    return JSONResponse({"status": "error", "message": msg}, status_code=status)


@router.post("/shopify/webhook")
async def shopify_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    from app.services import shopify_service as shopify

    raw = await request.body()
    if not shopify.verify_webhook(raw, request.headers.get("x-shopify-hmac-sha256"), settings.SHOPIFY_WEBHOOK_SECRET):
        return _no(401, "bad signature")
    shop = (request.headers.get("x-shopify-shop-domain") or "").strip().lower()
    if settings.SHOPIFY_SHOP_DOMAIN and shop and shop != settings.SHOPIFY_SHOP_DOMAIN.strip().lower():
        return _no(401, "unknown shop")
    topic = (request.headers.get("x-shopify-topic") or "").strip().lower()
    if topic not in SHOPIFY_TOPICS:
        return JSONResponse({"status": "ignored"})
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return _no(400, "not JSON")
    if topic in ("orders/cancelled", "orders/updated") and isinstance(payload, dict) and payload.get("id"):
        orders = [payload]          # a full signed order object
    else:                           # refunds / edits only name the order: ask Shopify for its current state
        order_id = payload.get("order_id") or (payload.get("order_edit") or {}).get("order_id")
        if not order_id:
            return _no(400, "no order id")
        try:
            client = shopify.ShopifyClient.from_settings()
            try:
                orders = [await client.order(str(order_id))]
            finally:
                await client.aclose()
        except shopify.ShopifyError:
            return _no(503, "could not read the order from Shopify; retry")
    result = await shopify.reconcile_orders(db, orders)
    if result.failed:
        return _no(500, "reconcile failed; retry")
    return JSONResponse({"status": "ok", "cancelled": result.cancelled, "exceptions": result.exceptions})


@router.post("/woocommerce/webhook")
async def woocommerce_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    from app.services import woocommerce_service as woo

    raw = await request.body()
    if not woo.verify_webhook(raw, request.headers.get("x-wc-webhook-signature"), settings.WOOCOMMERCE_WEBHOOK_SECRET):
        return _no(401, "bad signature")
    topic = (request.headers.get("x-wc-webhook-topic") or "").strip().lower()
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return JSONResponse({"status": "pong"})            # WooCommerce's "webhook_id=N" ping when a webhook is saved
    if not topic.startswith("order.") or not isinstance(payload, dict) or not payload.get("id"):
        return JSONResponse({"status": "ignored"})
    if topic == "order.deleted":                           # deleted in WooCommerce = gone, like trash
        payload = {**payload, "status": "trash"}
    result = await woo.reconcile_orders(db, [payload])
    if result.failed:
        return _no(500, "reconcile failed; retry")
    return JSONResponse({"status": "ok", "cancelled": result.cancelled, "exceptions": result.exceptions})
