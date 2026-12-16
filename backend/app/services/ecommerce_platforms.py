"""M60 one dispatch table for every web-shop / marketplace connector (Shopify, WooCommerce, Jumia): the manual sync endpoints, the
integration console and the periodic reconcile all go through it, so several platforms can be active at once for a company."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from app.core.config import settings
from app.services import ecommerce_import as imp


@dataclass(frozen=True)
class Platform:
    code: str
    label: str
    module: Any
    configured: Callable[[], bool]
    client: Callable[[], Any]                 # raises the module's error when not configured
    customer_id: Callable[[], str]
    needs_setup: str                          # what to configure, shown when it is not


def _platforms() -> dict[str, Platform]:
    from app.services import jumia_service as jum, shopify_service as shop, woocommerce_service as woo
    return {
        "SHOPIFY": Platform("SHOPIFY", "Shopify", shop, shop.shopify_configured, shop.ShopifyClient.from_settings,
                            lambda: settings.SHOPIFY_CUSTOMER_ID, "SHOPIFY_SHOP_DOMAIN / SHOPIFY_ACCESS_TOKEN"),
        "WOOCOMMERCE": Platform("WOOCOMMERCE", "WooCommerce", woo, woo.woocommerce_configured, woo.WooClient.from_settings,
                                lambda: settings.WOOCOMMERCE_CUSTOMER_ID, "WOOCOMMERCE_SITE_URL / consumer key / consumer secret"),
        "JUMIA": Platform("JUMIA", "Jumia", jum, jum.jumia_configured, jum.JumiaClient.from_settings,
                          lambda: settings.JUMIA_CUSTOMER_ID, "JUMIA_BASE_URL / JUMIA_USER_ID / JUMIA_API_KEY"),
    }


def get(code: str) -> Optional[Platform]:
    return _platforms().get((code or "").strip().upper())


def all_platforms() -> list[Platform]:
    return list(_platforms().values())


def configured_platforms() -> list[Platform]:
    return [p for p in all_platforms() if p.configured()]
