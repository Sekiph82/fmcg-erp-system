from __future__ import annotations

from dataclasses import asdict, dataclass
from importlib import import_module
import logging
from typing import Iterable

from fastapi import APIRouter, Depends
from fastapi.routing import APIRoute

from app.core.ai_modes import AIMode, MODULE_AI_MODES


logger = logging.getLogger(__name__)
DEFAULT_ACTIONS = ("view", "create", "edit", "delete", "export")

SCOPED_PERMISSION_ACTION_ALIASES: dict[str, tuple[str, ...]] = {
    "view": (
        "view_all",
        "view_own_scope",
        "view_own_company",
        "view_own_branch",
        "view_own_warehouse",
        "view_own_factory",
        "view_own_line",
        "view_own_department",
        "view_own_region",
        "view_own_category",
    ),
    "create": ("create_all", "create_own_scope"),
    "edit": (
        "edit_all",
        "edit_own_scope",
        "edit_own_company",
        "edit_own_branch",
        "edit_own_warehouse",
        "edit_own_factory",
        "edit_own_line",
        "edit_own_department",
        "edit_own_region",
        "edit_own_category",
    ),
    "delete": ("delete_all", "delete_own_scope"),
    "approve": ("approve_all", "approve_own_scope"),
    "post": ("post_all", "post_own_scope", "post_own_company"),
    "release": ("release_all", "release_own_scope", "release_own_factory"),
    "close": ("close_all", "close_own_scope", "close_own_factory"),
    "cancel": ("cancel_all", "cancel_own_scope"),
    "adjust": ("adjust_all", "adjust_own_scope"),
    "receive": ("receive_all", "receive_own_scope"),
    "dispatch": ("dispatch_all", "dispatch_own_scope"),
    "transfer": ("transfer_all", "transfer_own_scope"),
    "export": ("export_all", "export_own_scope"),
    "import": ("import_all", "import_own_scope"),
}


@dataclass(frozen=True)
class ModuleDefinition:
    key: str
    label: str
    route_prefix: str
    import_path: str
    permission_actions: tuple[str, ...]
    sidebar_group: str
    icon_key: str
    ai_mode: str
    enabled: bool = True
    critical: bool = False

    @property
    def permission_codes(self) -> tuple[str, ...]:
        return tuple(f"{self.key}.{action}" for action in self.permission_actions)

    def to_manifest(self) -> dict:
        data = asdict(self)
        data["permission_actions"] = list(self.permission_actions)
        data["permission_codes"] = list(self.permission_codes)
        return data


@dataclass(frozen=True)
class EndpointRouteDefinition:
    key: str
    route_prefix: str
    import_path: str
    tags: tuple[str, ...]
    enabled: bool = True
    critical: bool = True
    # External sign-in realm (portal/supplier): the module exposes ``public`` (sign-in) and ``router`` (every route
    # guarded by its own realm dependency); no staff session is attached.
    external_realm: bool = False


MODULE_DEFINITIONS: tuple[ModuleDefinition, ...] = (
    ModuleDefinition(
        key="users",
        label="Users",
        route_prefix="/users",
        import_path="app.api.v1.endpoints.users",
        permission_actions=("view", "create", "edit", "delete"),
        sidebar_group="Administration",
        icon_key="users",
        ai_mode=AIMode.RULE_BASED,
        critical=True,
    ),
    ModuleDefinition(
        key="roles",
        label="Roles",
        route_prefix="/roles",
        import_path="app.api.v1.endpoints.roles",
        permission_actions=("view", "create", "edit", "delete"),
        sidebar_group="Administration",
        icon_key="shield",
        ai_mode=AIMode.RULE_BASED,
        critical=True,
    ),
    ModuleDefinition(
        key="inventory",
        label="Inventory",
        route_prefix="/inventory",
        import_path="app.api.v1.endpoints.inventory",
        permission_actions=DEFAULT_ACTIONS,
        sidebar_group="Supply Chain",
        icon_key="boxes",
        ai_mode=MODULE_AI_MODES.get("inventory", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="production",
        label="Production",
        route_prefix="/production",
        import_path="app.api.v1.endpoints.production",
        permission_actions=("view", "create", "edit", "approve", "export"),
        sidebar_group="Manufacturing",
        icon_key="factory",
        ai_mode=MODULE_AI_MODES.get("production", AIMode.STATISTICAL),
        critical=True,
    ),
    ModuleDefinition(
        key="planning",
        label="Advanced Planning",
        route_prefix="/planning",
        import_path="app.api.v1.endpoints.planning",
        permission_actions=("view", "create", "edit", "approve", "calculate", "export"),
        sidebar_group="Manufacturing",
        icon_key="calendar-range",
        ai_mode=MODULE_AI_MODES.get("planning", AIMode.STATISTICAL),
        critical=True,
    ),
    ModuleDefinition(
        key="npd",
        label="New Product Development",
        route_prefix="/npd-workflow",
        import_path="app.api.v1.endpoints.npd_workflow",
        permission_actions=("view", "create", "edit", "approve", "advance", "pilot", "export"),
        sidebar_group="Manufacturing",
        icon_key="flask-conical",
        ai_mode=MODULE_AI_MODES.get("npd", AIMode.HYBRID),
        critical=True,
    ),
    ModuleDefinition(
        key="bom",
        label="Advanced BOM / Formula",
        route_prefix="/bom",
        import_path="app.api.v1.endpoints.bom",
        permission_actions=("view", "create", "edit", "delete", "approve", "release", "archive", "cost", "ai", "export"),
        sidebar_group="Manufacturing",
        icon_key="layers",
        ai_mode=MODULE_AI_MODES.get("bom", AIMode.HYBRID),
        critical=True,
    ),
    ModuleDefinition(
        key="recipe",
        label="Recipes",
        route_prefix="/recipes",
        import_path="app.api.v1.endpoints.recipes",
        permission_actions=("view", "create", "edit", "delete", "approve", "obsolete", "export", "composition"),
        sidebar_group="Manufacturing",
        icon_key="book-open-check",
        ai_mode=MODULE_AI_MODES.get("recipe", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="procurement",
        label="Procurement",
        route_prefix="/procurement",
        import_path="app.api.v1.endpoints.procurement",
        permission_actions=("view", "create", "edit", "delete", "approve", "receive", "post", "cancel", "export", "import"),
        sidebar_group="Supply Chain",
        icon_key="shopping-cart",
        ai_mode=MODULE_AI_MODES.get("procurement", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="sales",
        label="Sales",
        route_prefix="/sales",
        import_path="app.api.v1.endpoints.sales",
        permission_actions=("view", "create", "edit", "approve", "cancel", "convert", "export", "import"),
        sidebar_group="Commercial",
        icon_key="receipt",
        ai_mode=MODULE_AI_MODES.get("sales", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="crm",
        label="CRM",
        route_prefix="/crm",
        import_path="app.api.v1.endpoints.crm_pipeline",
        permission_actions=("view", "create", "edit", "delete", "approve", "cancel", "convert", "export", "import"),
        sidebar_group="Commercial",
        icon_key="handshake",
        ai_mode=MODULE_AI_MODES.get("crm", AIMode.HYBRID),
        critical=True,
    ),
    ModuleDefinition(
        key="finance",
        label="Finance",
        route_prefix="/finance",
        import_path="app.api.v1.endpoints.finance",
        permission_actions=("view", "create", "edit", "approve", "export", "configure"),
        sidebar_group="Finance",
        icon_key="wallet",
        ai_mode=MODULE_AI_MODES.get("finance", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="hr",
        label="Human Resources",
        route_prefix="/hr",
        import_path="app.api.v1.endpoints.hr",
        permission_actions=("view", "create", "edit", "approve", "export"),
        sidebar_group="HR & Payroll",
        icon_key="users-round",
        ai_mode=MODULE_AI_MODES.get("hr", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="payroll_ke",
        label="Kenya Payroll",
        route_prefix="/payroll-ke",
        import_path="app.api.v1.endpoints.payroll_ke",
        permission_actions=("view", "create", "approve", "export"),
        sidebar_group="HR & Payroll",
        icon_key="banknote",
        ai_mode=MODULE_AI_MODES.get("payroll_ke", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="quality",
        label="Quality",
        route_prefix="/quality",
        import_path="app.api.v1.endpoints.quality",
        permission_actions=("view", "create", "edit", "approve", "export", "gate_configure"),
        sidebar_group="Manufacturing",
        icon_key="clipboard-check",
        ai_mode=MODULE_AI_MODES.get("quality", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="consumer_complaints",
        label="Consumer Complaints",
        route_prefix="/consumer-complaints",
        import_path="app.api.v1.endpoints.consumer_complaints",
        permission_actions=("view", "create", "edit", "delete", "approve", "close", "link_recall", "export"),
        sidebar_group="Quality & Compliance",
        icon_key="message-square-warning",
        ai_mode=MODULE_AI_MODES.get("consumer_complaints", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="gs1",
        label="GS1 / Label Printing",
        route_prefix="/gs1",
        import_path="app.api.v1.endpoints.gs1",
        permission_actions=("view", "create", "edit", "approve", "print", "report", "admin"),
        sidebar_group="Compliance",
        icon_key="barcode",
        ai_mode=MODULE_AI_MODES.get("gs1", AIMode.RULE_BASED),
        critical=False,
    ),
    ModuleDefinition(
        key="maintenance",
        label="Maintenance",
        route_prefix="/maintenance",
        import_path="app.api.v1.endpoints.maintenance",
        permission_actions=("view", "create", "edit", "delete", "predict", "review_prediction", "export"),
        sidebar_group="Factory Operations",
        icon_key="wrench",
        ai_mode=MODULE_AI_MODES.get("maintenance", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="utilities",
        label="Utilities",
        route_prefix="/utilities",
        import_path="app.api.v1.endpoints.utilities",
        permission_actions=DEFAULT_ACTIONS,
        sidebar_group="Factory Operations",
        icon_key="gauge",
        ai_mode=MODULE_AI_MODES.get("utilities", AIMode.HYBRID),
        critical=True,
    ),
    ModuleDefinition(
        key="reports",
        label="Report Builder",
        route_prefix="/reports-builder",
        import_path="app.api.v1.endpoints.report_builder",
        permission_actions=("view", "create", "edit", "run", "export", "admin"),
        sidebar_group="Analytics",
        icon_key="bar-chart",
        ai_mode=MODULE_AI_MODES.get("reports", AIMode.RULE_BASED),
        critical=False,
    ),
    ModuleDefinition(
        key="notifications",
        label="Notification Center",
        route_prefix="/notifications",
        import_path="app.api.v1.endpoints.notifications",
        permission_actions=("view", "manage", "send", "configure", "report", "admin"),
        sidebar_group="Communication",
        icon_key="bell",
        ai_mode=MODULE_AI_MODES.get("notifications", AIMode.RULE_BASED),
        critical=False,
    ),
    ModuleDefinition(
        key="documents",
        label="Documents",
        route_prefix="/documents",
        import_path="app.api.v1.endpoints.documents",
        permission_actions=("view", "create", "edit", "approve", "archive", "export"),
        sidebar_group="Administration",
        icon_key="file-text",
        ai_mode=MODULE_AI_MODES.get("documents", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="knowledge_base",
        label="Knowledge Base",
        route_prefix="/kb",
        import_path="app.api.v1.endpoints.knowledge_base",
        permission_actions=("view", "create", "edit", "publish", "delete", "admin"),
        sidebar_group="Administration",
        icon_key="book-open",
        ai_mode=MODULE_AI_MODES.get("knowledge_base", AIMode.RULE_BASED),
        critical=False,
    ),
    ModuleDefinition(
        key="esign",
        label="Electronic Signatures",
        route_prefix="/esign",
        import_path="app.api.v1.endpoints.esign",
        permission_actions=("view", "request", "sign", "cancel", "admin"),
        sidebar_group="Administration",
        icon_key="signature",
        ai_mode=MODULE_AI_MODES.get("esign", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="ai",
        label="AI & Intelligence",
        route_prefix="/ai",
        import_path="app.api.v1.endpoints.ai",
        permission_actions=("view", "create", "edit", "approve", "export", "configure"),
        sidebar_group="Intelligence",
        icon_key="brain",
        ai_mode=AIMode.LLM_POWERED,
        critical=False,
    ),
    ModuleDefinition(
        key="shelf_life",
        label="Shelf-Life / FEFO",
        route_prefix="/shelf-life",
        import_path="app.api.v1.endpoints.shelf_life",
        permission_actions=("view", "create", "edit", "approve", "hold", "dispose", "report"),
        sidebar_group="Supply Chain",
        icon_key="calendar-clock",
        ai_mode=MODULE_AI_MODES.get("shelf_life", AIMode.RULE_BASED),
        critical=True,
    ),
    ModuleDefinition(
        key="iot",
        label="IoT / Machine Streaming",
        route_prefix="/iot",
        import_path="app.api.v1.endpoints.iot",
        permission_actions=("view", "ingest", "configure", "acknowledge", "export", "admin"),
        sidebar_group="Operations",
        icon_key="radio-tower",
        ai_mode=MODULE_AI_MODES.get("iot", AIMode.RULE_BASED),
        critical=False,
    ),
    ModuleDefinition(
        key="company",
        label="Company & Branches",
        route_prefix="/companies",
        import_path="app.api.v1.endpoints.company",
        permission_actions=("view", "create", "edit", "delete", "export", "manage"),
        sidebar_group="Administration",
        icon_key="building",
        ai_mode=AIMode.RULE_BASED,
        critical=True,
    ),
    ModuleDefinition(
        key="mps",
        label="Master Production Scheduling",
        route_prefix="/mps",
        import_path="app.api.v1.endpoints.mps",
        permission_actions=("view", "create", "edit", "approve", "release", "calculate", "simulate", "ai"),
        sidebar_group="Manufacturing",
        icon_key="calendar-clock",
        ai_mode=MODULE_AI_MODES.get("mps", AIMode.STATISTICAL),
        critical=True,
    ),
)


ENDPOINT_ROUTE_DEFINITIONS: tuple[EndpointRouteDefinition, ...] = (
    EndpointRouteDefinition(key="health", route_prefix="/health", import_path="app.api.v1.endpoints.health", tags=('health',)),
    EndpointRouteDefinition(key="modules", route_prefix="/modules", import_path="app.api.v1.endpoints.modules", tags=('modules',)),
    EndpointRouteDefinition(key="search", route_prefix="/search", import_path="app.api.v1.endpoints.search", tags=('search',)),
    EndpointRouteDefinition(key="security_monitor", route_prefix="/security", import_path="app.api.v1.endpoints.security_monitor", tags=('security',)),
    EndpointRouteDefinition(key="auth", route_prefix="/auth", import_path="app.api.v1.endpoints.auth", tags=('auth',)),
    EndpointRouteDefinition(key="two_factor", route_prefix="/auth/2fa", import_path="app.api.v1.endpoints.two_factor", tags=('2fa',)),
    EndpointRouteDefinition(key="webhooks", route_prefix="/webhooks", import_path="app.api.v1.endpoints.webhooks", tags=('webhooks',)),
    EndpointRouteDefinition(key="fleet", route_prefix="/fleet", import_path="app.api.v1.endpoints.fleet", tags=('fleet',)),
    EndpointRouteDefinition(key="cycle_count", route_prefix="/cycle-count", import_path="app.api.v1.endpoints.cycle_count", tags=('cycle-count',)),
    EndpointRouteDefinition(key="audit", route_prefix="/audit", import_path="app.api.v1.endpoints.audit", tags=('audit',)),
    EndpointRouteDefinition(key="logs", route_prefix="/logs", import_path="app.api.v1.endpoints.logs", tags=('logs',)),
    EndpointRouteDefinition(key="suppliers", route_prefix="/suppliers", import_path="app.api.v1.endpoints.suppliers", tags=('suppliers',)),
    EndpointRouteDefinition(key="products", route_prefix="/products", import_path="app.api.v1.endpoints.products", tags=('products',)),
    EndpointRouteDefinition(key="materials", route_prefix="/materials", import_path="app.api.v1.endpoints.materials", tags=('materials',)),
    EndpointRouteDefinition(key="warehouses", route_prefix="/warehouses", import_path="app.api.v1.endpoints.warehouses", tags=('warehouses',)),
    EndpointRouteDefinition(key="wms", route_prefix="/wms", import_path="app.api.v1.endpoints.wms", tags=('wms',)),
    EndpointRouteDefinition(key="logistics", route_prefix="/logistics", import_path="app.api.v1.endpoints.logistics", tags=('logistics',)),
    EndpointRouteDefinition(key="tax_regulatory", route_prefix="/tax", import_path="app.api.v1.endpoints.tax_regulatory", tags=('tax-regulatory',)),
    EndpointRouteDefinition(key="dashboard", route_prefix="/dashboard", import_path="app.api.v1.endpoints.dashboard", tags=('dashboard',)),
    EndpointRouteDefinition(key="integrations", route_prefix="/integrations", import_path="app.api.v1.endpoints.integrations", tags=('integrations',)),
    EndpointRouteDefinition(key="distributors", route_prefix="/distributors", import_path="app.api.v1.endpoints.distributors", tags=('distributors',)),
    EndpointRouteDefinition(key="field_sales", route_prefix="/field-sales", import_path="app.api.v1.endpoints.field_sales", tags=('field-sales',)),
    EndpointRouteDefinition(key="delivery", route_prefix="/delivery", import_path="app.api.v1.endpoints.delivery", tags=('delivery',)),
    EndpointRouteDefinition(key="ess_self", route_prefix="/ess-self", import_path="app.api.v1.endpoints.ess_self", tags=('ess-self',)),
    EndpointRouteDefinition(key="field_app", route_prefix="/field", import_path="app.api.v1.endpoints.field_app", tags=('field-app',)),
    EndpointRouteDefinition(key="collections", route_prefix="/collections", import_path="app.api.v1.endpoints.collections", tags=('collections',)),
    EndpointRouteDefinition(key="returns_mgmt", route_prefix="/returns", import_path="app.api.v1.endpoints.returns_mgmt", tags=('returns',)),
    EndpointRouteDefinition(key="pricing", route_prefix="/pricing", import_path="app.api.v1.endpoints.pricing", tags=('pricing',)),
    EndpointRouteDefinition(key="analytics", route_prefix="/analytics", import_path="app.api.v1.endpoints.analytics", tags=('analytics',)),
    EndpointRouteDefinition(key="bulk_import", route_prefix="/bulk-import", import_path="app.api.v1.endpoints.bulk_import", tags=('bulk-import',)),
    EndpointRouteDefinition(key="marketing", route_prefix="/marketing", import_path="app.api.v1.endpoints.marketing", tags=('marketing',)),
    EndpointRouteDefinition(key="production_advanced", route_prefix="/production-adv", import_path="app.api.v1.endpoints.production_advanced", tags=('production-advanced',)),
    EndpointRouteDefinition(key="production_costing", route_prefix="/production-cost", import_path="app.api.v1.endpoints.production_costing", tags=('production-costing',)),
    EndpointRouteDefinition(key="production_ai", route_prefix="/production-ai", import_path="app.api.v1.endpoints.production_ai", tags=('production-ai',)),
    EndpointRouteDefinition(key="utility_management", route_prefix="/utility-management", import_path="app.api.v1.endpoints.utility_management", tags=('utility-management',)),
    EndpointRouteDefinition(key="electricity", route_prefix="/electricity", import_path="app.api.v1.endpoints.electricity", tags=('electricity',)),
    EndpointRouteDefinition(key="water", route_prefix="/water", import_path="app.api.v1.endpoints.water", tags=('water',)),
    EndpointRouteDefinition(key="soft_water", route_prefix="/soft-water", import_path="app.api.v1.endpoints.soft_water", tags=('soft-water',)),
    EndpointRouteDefinition(key="steam", route_prefix="/steam", import_path="app.api.v1.endpoints.steam", tags=('steam',)),
    EndpointRouteDefinition(key="compressor", route_prefix="/compressor", import_path="app.api.v1.endpoints.compressor", tags=('compressor',)),
    EndpointRouteDefinition(key="solar", route_prefix="/solar", import_path="app.api.v1.endpoints.solar", tags=('solar',)),
    EndpointRouteDefinition(key="chemical_treatment", route_prefix="/chemical-treatment", import_path="app.api.v1.endpoints.chemical_treatment", tags=('chemical-treatment',)),
    EndpointRouteDefinition(key="wastewater", route_prefix="/wastewater", import_path="app.api.v1.endpoints.wastewater", tags=('wastewater',)),
    EndpointRouteDefinition(key="machine_utility", route_prefix="/machine-utility", import_path="app.api.v1.endpoints.machine_utility", tags=('machine-utility',)),
    EndpointRouteDefinition(key="utility_billing", route_prefix="/billing", import_path="app.api.v1.endpoints.utility_billing", tags=('utility-billing',)),
    EndpointRouteDefinition(key="utility_integration", route_prefix="/utility-management", import_path="app.api.v1.endpoints.utility_integration", tags=('utility-integration',)),
    EndpointRouteDefinition(key="utilities_reports", route_prefix="/utilities-reports", import_path="app.api.v1.endpoints.utilities_reports", tags=('utilities-reports',)),
    EndpointRouteDefinition(key="utility_alarm", route_prefix="/alarms", import_path="app.api.v1.endpoints.utility_alarm", tags=('utility-alarms',)),
    EndpointRouteDefinition(key="utility_kpi", route_prefix="/utility-kpi", import_path="app.api.v1.endpoints.utility_kpi", tags=('utility-kpi',)),
    EndpointRouteDefinition(key="mrp", route_prefix="/mrp", import_path="app.api.v1.endpoints.mrp", tags=('mrp',)),
    # mps promoted to MODULE_DEFINITIONS — see above
    EndpointRouteDefinition(key="production_execution", route_prefix="/production-execution", import_path="app.api.v1.endpoints.production_execution", tags=('production-execution',)),
    EndpointRouteDefinition(key="shop_floor", route_prefix="/shop-floor", import_path="app.api.v1.endpoints.shop_floor", tags=('shop-floor',)),
    EndpointRouteDefinition(key="material_flow", route_prefix="/material-flow", import_path="app.api.v1.endpoints.material_flow", tags=('material-flow',)),
    EndpointRouteDefinition(key="machine_operator", route_prefix="/machine-ops", import_path="app.api.v1.endpoints.machine_operator", tags=('machine-operator',)),
    # shelf_life promoted to MODULE_DEFINITIONS — see above
    EndpointRouteDefinition(key="traceability", route_prefix="/traceability", import_path="app.api.v1.endpoints.traceability", tags=('traceability',)),
    EndpointRouteDefinition(key="qms", route_prefix="/qms", import_path="app.api.v1.endpoints.qms", tags=('qms',)),
    EndpointRouteDefinition(key="quality_enterprise", route_prefix="/quality-enterprise", import_path="app.api.v1.endpoints.quality_enterprise", tags=('quality-enterprise',)),
    # gs1 promoted to MODULE_DEFINITIONS — see above
    EndpointRouteDefinition(key="allergen", route_prefix="/allergen", import_path="app.api.v1.endpoints.allergen", tags=('allergen',)),
    EndpointRouteDefinition(key="procurement_suggestion", route_prefix="/procurement/suggestions", import_path="app.api.v1.endpoints.procurement_suggestion", tags=('procurement-suggestions',)),
    EndpointRouteDefinition(key="subcontracting", route_prefix="/subcontracting", import_path="app.api.v1.endpoints.subcontracting", tags=('subcontracting',)),
    EndpointRouteDefinition(key="landed_cost", route_prefix="/landed-cost", import_path="app.api.v1.endpoints.landed_cost", tags=('landed-cost',)),
    EndpointRouteDefinition(key="invoice_match", route_prefix="/invoice-match", import_path="app.api.v1.endpoints.invoice_match", tags=('invoice-match',)),
    EndpointRouteDefinition(key="bank_reconciliation", route_prefix="/bank-reconciliation", import_path="app.api.v1.endpoints.bank_reconciliation", tags=('bank-reconciliation',)),
    EndpointRouteDefinition(key="fixed_assets", route_prefix="/fixed-assets", import_path="app.api.v1.endpoints.fixed_assets", tags=('fixed-assets',)),
    EndpointRouteDefinition(key="dimensions", route_prefix="/dimensions", import_path="app.api.v1.endpoints.dimensions", tags=('dimensions',)),
    EndpointRouteDefinition(key="promotions", route_prefix="/promotions", import_path="app.api.v1.endpoints.promotions", tags=('promotions',)),
    EndpointRouteDefinition(key="tpm", route_prefix="/tpm", import_path="app.api.v1.endpoints.tpm", tags=('tpm',)),
    EndpointRouteDefinition(key="portal", route_prefix="/portal", import_path="app.api.v1.endpoints.portal", tags=('portal',)),
    EndpointRouteDefinition(key="portal_self", route_prefix="/portal-self", import_path="app.api.v1.endpoints.portal_self", tags=('portal-self',), external_realm=True),
    EndpointRouteDefinition(key="dealer_network", route_prefix="/dealer-network", import_path="app.api.v1.endpoints.dealer_network", tags=('dealer-network',)),
    EndpointRouteDefinition(key="dealer_self", route_prefix="/dealer-self", import_path="app.api.v1.endpoints.dealer_self", tags=('dealer-self',), external_realm=True),
    EndpointRouteDefinition(key="supplier_portal", route_prefix="/supplier-portal", import_path="app.api.v1.endpoints.supplier_portal", tags=('supplier-portal',)),
    EndpointRouteDefinition(key="supplier_self", route_prefix="/supplier-self", import_path="app.api.v1.endpoints.supplier_self", tags=('supplier-self',), external_realm=True),
    EndpointRouteDefinition(key="dunning", route_prefix="/dunning", import_path="app.api.v1.endpoints.dunning", tags=('dunning',)),
    EndpointRouteDefinition(key="price_list", route_prefix="/price-lists", import_path="app.api.v1.endpoints.price_list", tags=('price-lists',)),
    EndpointRouteDefinition(key="subscription", route_prefix="/recurring-orders", import_path="app.api.v1.endpoints.subscription", tags=('recurring-orders',)),
    EndpointRouteDefinition(key="van_sales", route_prefix="/van-sales", import_path="app.api.v1.endpoints.van_sales", tags=('van-sales',)),
    EndpointRouteDefinition(key="contracts", route_prefix="/contracts", import_path="app.api.v1.endpoints.contracts", tags=('contracts',)),
    EndpointRouteDefinition(key="moto_sales", route_prefix="/moto-sales", import_path="app.api.v1.endpoints.moto_sales", tags=('moto-sales',)),
    EndpointRouteDefinition(key="commissions", route_prefix="/commissions", import_path="app.api.v1.endpoints.commissions", tags=('commissions',)),
    EndpointRouteDefinition(key="expenses", route_prefix="/expenses", import_path="app.api.v1.endpoints.expenses", tags=('expenses',)),
    EndpointRouteDefinition(key="recruitment", route_prefix="/recruitment", import_path="app.api.v1.endpoints.recruitment", tags=('recruitment',)),
    EndpointRouteDefinition(key="ess", route_prefix="/ess", import_path="app.api.v1.endpoints.ess", tags=('ess',)),
    EndpointRouteDefinition(key="appraisals", route_prefix="/appraisals", import_path="app.api.v1.endpoints.appraisals", tags=('appraisals',)),
    EndpointRouteDefinition(key="training", route_prefix="/training", import_path="app.api.v1.endpoints.training", tags=('training',)),
    EndpointRouteDefinition(key="timesheets", route_prefix="/timesheets", import_path="app.api.v1.endpoints.timesheets", tags=('timesheets',)),
    # notifications promoted to MODULE_DEFINITIONS — see above
    EndpointRouteDefinition(key="kanban", route_prefix="/kanban", import_path="app.api.v1.endpoints.kanban", tags=('kanban',)),
    # report_builder promoted to MODULE_DEFINITIONS — see below
    EndpointRouteDefinition(key="calendar", route_prefix="/calendar", import_path="app.api.v1.endpoints.calendar", tags=('calendar',)),
    EndpointRouteDefinition(key="chatter", route_prefix="/chatter", import_path="app.api.v1.endpoints.chatter", tags=('chatter',)),
    EndpointRouteDefinition(key="custom_fields", route_prefix="/custom-fields", import_path="app.api.v1.endpoints.custom_fields", tags=('custom-fields',)),
    EndpointRouteDefinition(key="secondary_sales", route_prefix="/secondary-sales", import_path="app.api.v1.endpoints.secondary_sales", tags=('secondary-sales',)),
    EndpointRouteDefinition(key="esg", route_prefix="/esg", import_path="app.api.v1.endpoints.esg", tags=('esg',)),
    EndpointRouteDefinition(key="serial_tracking", route_prefix="/inventory/serials", import_path="app.api.v1.endpoints.serial_tracking", tags=('serial-tracking',)),
    EndpointRouteDefinition(key="approvals", route_prefix="/approvals", import_path="app.api.v1.endpoints.approvals", tags=('approvals',)),
    EndpointRouteDefinition(key="messaging", route_prefix="/messaging", import_path="app.api.v1.endpoints.messaging", tags=('messaging',)),
    EndpointRouteDefinition(key="email_integration", route_prefix="/email", import_path="app.api.v1.endpoints.email_integration", tags=('email',)),
    # company promoted to ModuleDefinition (GAP-025G)
    EndpointRouteDefinition(key="whatsapp", route_prefix="/whatsapp", import_path="app.api.v1.endpoints.whatsapp", tags=('whatsapp',)),
    EndpointRouteDefinition(key="quotation", route_prefix="/quotes", import_path="app.api.v1.endpoints.quotation", tags=('quotes',)),
    EndpointRouteDefinition(key="crm_unsubscribe_public", route_prefix="/public/unsubscribe", import_path="app.api.v1.endpoints.crm_unsubscribe_public", tags=('crm',)),
    EndpointRouteDefinition(key="meetings_public", route_prefix="/public/calendar", import_path="app.api.v1.endpoints.meetings_public", tags=('meetings',)),
    EndpointRouteDefinition(key="documents_public", route_prefix="/public/documents", import_path="app.api.v1.endpoints.documents_public", tags=('quotes',)),
    EndpointRouteDefinition(key="business_cards", route_prefix="/hr", import_path="app.api.v1.endpoints.business_cards", tags=('hr',)),
    EndpointRouteDefinition(key="attendance_gate", route_prefix="/attendance-gate", import_path="app.api.v1.endpoints.attendance_gate", tags=('hr',)),  # M58.S01.T001
    EndpointRouteDefinition(key="business_cards_public", route_prefix="/public/cards", import_path="app.api.v1.endpoints.business_cards_public", tags=('hr',)),
    EndpointRouteDefinition(key="crm_tracking_public", route_prefix="/public/t", import_path="app.api.v1.endpoints.crm_tracking_public", tags=('crm',)),
    EndpointRouteDefinition(key="crm_engagement", route_prefix="/crm-engagement", import_path="app.api.v1.endpoints.crm_engagement", tags=('crm',)),
    EndpointRouteDefinition(key="sales_quotas", route_prefix="/sales-quotas", import_path="app.api.v1.endpoints.sales_quotas", tags=('crm',)),
    EndpointRouteDefinition(key="crm_playbooks", route_prefix="/crm-playbooks", import_path="app.api.v1.endpoints.crm_playbooks", tags=('crm',)),
    EndpointRouteDefinition(key="deal_plans_public", route_prefix="/public/deal-plans", import_path="app.api.v1.endpoints.deal_plans_public", tags=('crm',)),
    EndpointRouteDefinition(key="crm_contacts", route_prefix="/crm-contacts", import_path="app.api.v1.endpoints.crm_contacts", tags=('crm',)),
    EndpointRouteDefinition(key="crm_teams", route_prefix="/crm-teams", import_path="app.api.v1.endpoints.crm_teams", tags=('crm',)),
    EndpointRouteDefinition(key="crm_workspace", route_prefix="/crm-workspace", import_path="app.api.v1.endpoints.crm_workspace", tags=('crm',)),
    EndpointRouteDefinition(key="crm_routing", route_prefix="/crm-routing", import_path="app.api.v1.endpoints.crm_routing", tags=('crm',)),
    EndpointRouteDefinition(key="email_designs", route_prefix="/email-designs", import_path="app.api.v1.endpoints.email_designs", tags=('marketing',)),
    EndpointRouteDefinition(key="mail_events_public", route_prefix="/public/mail-events", import_path="app.api.v1.endpoints.mail_events_public", tags=('marketing',)),
    EndpointRouteDefinition(key="deliverability", route_prefix="/deliverability", import_path="app.api.v1.endpoints.deliverability", tags=('marketing',)),
    EndpointRouteDefinition(key="web_analytics_public", route_prefix="/public/web", import_path="app.api.v1.endpoints.web_analytics_public", tags=('marketing',)),
    EndpointRouteDefinition(key="web_analytics", route_prefix="/web-analytics", import_path="app.api.v1.endpoints.web_analytics", tags=('marketing',)),
    EndpointRouteDefinition(key="access_tokens", route_prefix="/access-tokens", import_path="app.api.v1.endpoints.access_tokens", tags=('ai',)),
    EndpointRouteDefinition(key="mcp_server", route_prefix="/public/mcp", import_path="app.api.v1.endpoints.mcp_server", tags=('ai',)),
    EndpointRouteDefinition(key="crm_addin", route_prefix="/public/crm-addin", import_path="app.api.v1.endpoints.crm_addin", tags=('crm',)),
    EndpointRouteDefinition(key="ai_agents", route_prefix="/ai-agents", import_path="app.api.v1.endpoints.ai_agents", tags=('ai',)),
    EndpointRouteDefinition(key="customer_data", route_prefix="/customer-data", import_path="app.api.v1.endpoints.customer_data", tags=('crm',)),
    EndpointRouteDefinition(key="dedupe", route_prefix="/dedupe", import_path="app.api.v1.endpoints.dedupe", tags=('crm',)),
    EndpointRouteDefinition(key="custom_objects", route_prefix="/custom-objects", import_path="app.api.v1.endpoints.custom_objects", tags=('crm',)),
    EndpointRouteDefinition(key="sensitive_data", route_prefix="/sensitive-data", import_path="app.api.v1.endpoints.sensitive_data", tags=('security',)),
    EndpointRouteDefinition(key="impersonation", route_prefix="/impersonation", import_path="app.api.v1.endpoints.impersonation", tags=('security',)),
    EndpointRouteDefinition(key="sso", route_prefix="/sso", import_path="app.api.v1.endpoints.sso", tags=('auth',)),
    EndpointRouteDefinition(key="ecosystem_identity", route_prefix="/identity", import_path="app.api.v1.endpoints.ecosystem_identity", tags=('identity',)),  # M57.S03.T003
    # M57.S03.T005+: FormuLab/PackLab servers, service-account Bearer only (no staff session): an external realm
    EndpointRouteDefinition(key="ecosystem_imports", route_prefix="/ecosystem", import_path="app.api.v1.endpoints.ecosystem_imports", tags=('ecosystem',), external_realm=True),
    EndpointRouteDefinition(key="stock_adjustments", route_prefix="/stock-adjustments", import_path="app.api.v1.endpoints.stock_adjustments", tags=('inventory',)),  # M60 D2-D4 handheld + manager approval
    EndpointRouteDefinition(key="ecosystem_proposals", route_prefix="/ecosystem-proposals", import_path="app.api.v1.endpoints.ecosystem_proposals", tags=('ecosystem',)),  # M57.S03.T004 staff decisions
    EndpointRouteDefinition(key="ecosystem_sync", route_prefix="/sync", import_path="app.api.v1.endpoints.ecosystem_sync", tags=('ecosystem',), external_realm=True),  # M57.S03.T001
    EndpointRouteDefinition(key="packaging_specs", route_prefix="/packaging-specs", import_path="app.api.v1.endpoints.packaging_specs", tags=('quality',)),  # M57.S03.T006 release gate
    EndpointRouteDefinition(key="payment_links", route_prefix="/payment-links", import_path="app.api.v1.endpoints.payment_links", tags=('sales',)),
    EndpointRouteDefinition(key="payment_links_public", route_prefix="/public/pay", import_path="app.api.v1.endpoints.payment_links_public", tags=('sales',)),
    EndpointRouteDefinition(key="sales_docs", route_prefix="/sales-docs", import_path="app.api.v1.endpoints.sales_docs", tags=('sales',)),
    EndpointRouteDefinition(key="sales_docs_public", route_prefix="/public/docs", import_path="app.api.v1.endpoints.sales_docs_public", tags=('sales',)),
    EndpointRouteDefinition(key="cms", route_prefix="/cms", import_path="app.api.v1.endpoints.cms", tags=('content',)),
    EndpointRouteDefinition(key="cms_public", route_prefix="/public/cms", import_path="app.api.v1.endpoints.cms_public", tags=('content',)),
    EndpointRouteDefinition(key="content_studio", route_prefix="/content-studio", import_path="app.api.v1.endpoints.content_studio", tags=('content',)),
    EndpointRouteDefinition(key="cms_poster_public", route_prefix="/public/cms", import_path="app.api.v1.endpoints.cms_poster_public", tags=('content',)),
    EndpointRouteDefinition(key="crm_workflow_hooks_public", route_prefix="/public/crm-workflow-hooks", import_path="app.api.v1.endpoints.crm_workflow_hooks_public", tags=('crm',)),
    EndpointRouteDefinition(key="sales_depth", route_prefix="/sales-depth", import_path="app.api.v1.endpoints.sales_depth", tags=('sales',)),
    EndpointRouteDefinition(key="sales_depth_public", route_prefix="/public/video", import_path="app.api.v1.endpoints.sales_depth_public", tags=('sales',)),
    EndpointRouteDefinition(key="platform_depth", route_prefix="/platform-depth", import_path="app.api.v1.endpoints.platform_depth", tags=('crm',)),
    EndpointRouteDefinition(key="platform_depth_public", route_prefix="/public/slack", import_path="app.api.v1.endpoints.platform_depth_public", tags=('crm',)),
    EndpointRouteDefinition(key="report_datasets", route_prefix="/report-datasets", import_path="app.api.v1.endpoints.report_datasets", tags=('reports',)),
    EndpointRouteDefinition(key="config_bundles", route_prefix="/config-bundles", import_path="app.api.v1.endpoints.config_bundles", tags=('admin',)),
    EndpointRouteDefinition(key="warehouse_exports", route_prefix="/warehouse-exports", import_path="app.api.v1.endpoints.warehouse_exports", tags=('reports',)),
    EndpointRouteDefinition(key="service_desk", route_prefix="/service-desk", import_path="app.api.v1.endpoints.service_desk", tags=('helpdesk',)),
    EndpointRouteDefinition(key="service_desk_public", route_prefix="/public/survey", import_path="app.api.v1.endpoints.service_desk_public", tags=('helpdesk',)),
    EndpointRouteDefinition(key="data_sync", route_prefix="/data-sync", import_path="app.api.v1.endpoints.data_sync", tags=('integrations',)),
    EndpointRouteDefinition(key="data_sync_public", route_prefix="/public/data-sync", import_path="app.api.v1.endpoints.data_sync_public", tags=('integrations',)),
    EndpointRouteDefinition(key="data_sync_io", route_prefix="/data-sync-io", import_path="app.api.v1.endpoints.data_sync_io", tags=('integrations',)),
    EndpointRouteDefinition(key="accountant_export", route_prefix="/accountant-export", import_path="app.api.v1.endpoints.accountant_export", tags=('finance',)),
    EndpointRouteDefinition(key="cpq", route_prefix="/cpq", import_path="app.api.v1.endpoints.cpq", tags=('sales',)),
    EndpointRouteDefinition(key="customer_intel", route_prefix="/customer-intel", import_path="app.api.v1.endpoints.customer_intel", tags=('crm',)),
    EndpointRouteDefinition(key="marketing_assets", route_prefix="/marketing-assets", import_path="app.api.v1.endpoints.marketing_assets", tags=('marketing',)),
    EndpointRouteDefinition(key="marketing_assets_public", route_prefix="/public/assets", import_path="app.api.v1.endpoints.marketing_assets_public", tags=('marketing',)),
    EndpointRouteDefinition(key="audiences", route_prefix="/audiences", import_path="app.api.v1.endpoints.audiences", tags=('marketing',)),
    EndpointRouteDefinition(key="ads", route_prefix="/ads", import_path="app.api.v1.endpoints.ads", tags=('marketing',)),
    EndpointRouteDefinition(key="social", route_prefix="/social", import_path="app.api.v1.endpoints.social", tags=('marketing',)),
    EndpointRouteDefinition(key="crm_channels", route_prefix="/crm-channels", import_path="app.api.v1.endpoints.crm_channels", tags=('crm',)),
    EndpointRouteDefinition(key="crm_channels_public", route_prefix="/public/channels", import_path="app.api.v1.endpoints.messaging_public", tags=('crm',)),
    EndpointRouteDefinition(key="social_webhook_public", route_prefix="/public/social/meta", import_path="app.api.v1.endpoints.social_webhook_public", tags=('marketing',)),
    EndpointRouteDefinition(key="social_tiktok_webhook_public", route_prefix="/public/social/tiktok", import_path="app.api.v1.endpoints.social_tiktok_webhook_public", tags=('marketing',)),  # M48.S01.T005
    EndpointRouteDefinition(key="social_link_public", route_prefix="/public/social/r", import_path="app.api.v1.endpoints.social_link_public", tags=('marketing',)),  # M56.S04.T001
    EndpointRouteDefinition(key="sms_inbound_public", route_prefix="/public/sms/inbound", import_path="app.api.v1.endpoints.sms_inbound_public", tags=('crm',)),  # M56.S04.T002
    EndpointRouteDefinition(key="voice_campaigns", route_prefix="/voice-campaigns", import_path="app.api.v1.endpoints.voice_campaigns", tags=('voip',)),  # M56.S06.T002
    EndpointRouteDefinition(key="voice_ai_internal", route_prefix="/voice-ai", import_path="app.api.v1.endpoints.voice_ai_internal", tags=('voip',)),  # M56.S06.T001
    EndpointRouteDefinition(key="ops_heartbeats", route_prefix="/ops", import_path="app.api.v1.endpoints.ops_heartbeats", tags=('admin',)),  # M56.S05.T001
    EndpointRouteDefinition(key="card_payments_public", route_prefix="/public/card-ipn", import_path="app.api.v1.endpoints.card_payments_public", tags=('sales',)),  # M48.S01.T010
    EndpointRouteDefinition(key="ecommerce_webhooks_public", route_prefix="/public/ecommerce", import_path="app.api.v1.endpoints.ecommerce_webhooks_public", tags=('sales',)),  # M60 web-shop webhooks
    EndpointRouteDefinition(key="esign_connect_public", route_prefix="/public/esign", import_path="app.api.v1.endpoints.esign_connect_public", tags=('esign',)),  # M48.S01.T009
    EndpointRouteDefinition(key="crm_consent_confirm_public", route_prefix="/public/consent-confirm", import_path="app.api.v1.endpoints.crm_consent_confirm_public", tags=('crm',)),  # M48.S01.T022 double opt-in
    EndpointRouteDefinition(key="meeting_series", route_prefix="/meeting-series", import_path="app.api.v1.endpoints.meeting_series", tags=('meetings',)),  # M49.S01.T001
    EndpointRouteDefinition(key="calendar_subscriptions", route_prefix="/calendar-subscriptions", import_path="app.api.v1.endpoints.calendar_subscriptions", tags=('meetings',)),  # M49.S01.T002
    EndpointRouteDefinition(key="calendar_hooks_public", route_prefix="/public/calendar-hooks", import_path="app.api.v1.endpoints.calendar_hooks_public", tags=('meetings',)),  # M49.S01.T002
    EndpointRouteDefinition(key="shared_mailboxes", route_prefix="/shared-mailboxes", import_path="app.api.v1.endpoints.shared_mailboxes", tags=('email',)),  # M49.S01.T003
    EndpointRouteDefinition(key="ads_lifecycle", route_prefix="/ads-lifecycle", import_path="app.api.v1.endpoints.ads_lifecycle", tags=('marketing',)),  # M49.S01.T006
    EndpointRouteDefinition(key="audience_sync", route_prefix="/audience-sync", import_path="app.api.v1.endpoints.audience_sync", tags=('marketing',)),  # M49.S01.T011
    EndpointRouteDefinition(key="marketing_studio", route_prefix="/marketing-studio", import_path="app.api.v1.endpoints.marketing_studio", tags=('marketing',)),  # M49.S01.T012
    EndpointRouteDefinition(key="m50_prospecting", route_prefix="/prospecting-agent", import_path="app.api.v1.endpoints.m50_prospecting", tags=('crm',)),  # M50.S01.T001-T004
    EndpointRouteDefinition(key="business_card_ocr", route_prefix="/crm/card-ocr", import_path="app.api.v1.endpoints.business_card_ocr", tags=('crm',)),  # M50.S01.T010
    EndpointRouteDefinition(key="cms_layout", route_prefix="/cms-layout", import_path="app.api.v1.endpoints.cms_layout", tags=('content',)),  # M51.S01.T001-T002
    EndpointRouteDefinition(key="m51_seo", route_prefix="/seo-pro", import_path="app.api.v1.endpoints.m51_seo", tags=('marketing',)),  # M51.S01.T003-T005
    EndpointRouteDefinition(key="m51_visitor_verify", route_prefix="/visitor-verification", import_path="app.api.v1.endpoints.m51_visitor_verify", tags=('marketing',)),  # M51.S01.T009
    EndpointRouteDefinition(key="m51_visitor_verify_public", route_prefix="/public/visitor-verify", import_path="app.api.v1.endpoints.m51_visitor_verify_public", tags=('marketing',)),  # M51.S01.T009
    EndpointRouteDefinition(key="m51_media", route_prefix="/media-studio", import_path="app.api.v1.endpoints.m51_media", tags=('content',)),  # M51.S01.T006/T007/T010
    EndpointRouteDefinition(key="m51_media_public", route_prefix="/public/media-files", import_path="app.api.v1.endpoints.m51_media_public", tags=('content',)),  # M51.S01.T010
    EndpointRouteDefinition(key="brand_vault", route_prefix="/brand-vault", import_path="app.api.v1.endpoints.brand_vault", tags=('marketing',)),  # M60 Brand Vault connector
    EndpointRouteDefinition(key="brand_vault_public", route_prefix="/public/brand-vault", import_path="app.api.v1.endpoints.brand_vault_public", tags=('marketing',)),  # M60 signed webhook + active media
    EndpointRouteDefinition(key="reliability", route_prefix="/reliability", import_path="app.api.v1.endpoints.reliability", tags=("admin",)),  # M52.S01.T004
    EndpointRouteDefinition(key="booking_pages", route_prefix="/booking-pages", import_path="app.api.v1.endpoints.booking_pages", tags=('meetings',)),
    EndpointRouteDefinition(key="booking_public", route_prefix="/public/book", import_path="app.api.v1.endpoints.booking_public", tags=('meetings',)),
    EndpointRouteDefinition(key="oauth_connections", route_prefix="/integrations/oauth", import_path="app.api.v1.endpoints.oauth_connections", tags=('integrations',)),
    EndpointRouteDefinition(key="crm_landing", route_prefix="/landing", import_path="app.api.v1.endpoints.crm_landing", tags=('crm',)),
    EndpointRouteDefinition(key="crm_landing_public", route_prefix="/public/lp", import_path="app.api.v1.endpoints.crm_landing_public", tags=('crm',)),
    EndpointRouteDefinition(key="conversation_intel", route_prefix="/conversation-intel", import_path="app.api.v1.endpoints.conversation_intel", tags=('crm',)),
    EndpointRouteDefinition(key="crm_workflows", route_prefix="/crm-workflows", import_path="app.api.v1.endpoints.crm_workflows", tags=('crm',)),
    EndpointRouteDefinition(key="crm_abm", route_prefix="/abm", import_path="app.api.v1.endpoints.crm_abm", tags=('crm',)),
    EndpointRouteDefinition(key="lookup", route_prefix="/lookup", import_path="app.api.v1.endpoints.lookup", tags=('lookup',)),
    EndpointRouteDefinition(key="barcodes", route_prefix="/barcodes", import_path="app.api.v1.endpoints.barcodes", tags=('barcodes',)),  # one scan resolver for every screen
    EndpointRouteDefinition(key="nps_public", route_prefix="/public/nps", import_path="app.api.v1.endpoints.nps_public", tags=('crm',)),
    EndpointRouteDefinition(key="chat_public", route_prefix="/public/chat", import_path="app.api.v1.endpoints.chat_public", tags=('crm',)),
    EndpointRouteDefinition(key="kb_public", route_prefix="/public/kb", import_path="app.api.v1.endpoints.kb_public", tags=('knowledge-base',)),
    EndpointRouteDefinition(key="crm_lead_forms_public", route_prefix="/public/lead-forms", import_path="app.api.v1.endpoints.crm_lead_forms_public", tags=('crm',)),
    EndpointRouteDefinition(key="helpdesk", route_prefix="/helpdesk", import_path="app.api.v1.endpoints.helpdesk", tags=('helpdesk',)),
    EndpointRouteDefinition(key="project", route_prefix="/projects", import_path="app.api.v1.endpoints.project", tags=('projects',)),
    EndpointRouteDefinition(key="pos", route_prefix="/pos", import_path="app.api.v1.endpoints.pos", tags=('pos',)),
    EndpointRouteDefinition(key="document_templates", route_prefix="/document-templates", import_path="app.api.v1.endpoints.document_templates", tags=('documents',)),  # M56.S01.T001
    EndpointRouteDefinition(key="bank_api", route_prefix="/bank-api", import_path="app.api.v1.endpoints.bank_api", tags=('bank-api',)),
    EndpointRouteDefinition(key="graphql", route_prefix="/graphql", import_path="app.api.v1.endpoints.graphql_api", tags=('graphql',)),
    EndpointRouteDefinition(key="surveys", route_prefix="/surveys", import_path="app.api.v1.endpoints.surveys", tags=('surveys',)),
    EndpointRouteDefinition(key="voice_cc", route_prefix="/calls/cc", import_path="app.api.v1.endpoints.voice_cc", tags=('voip',)),  # M49.S01.T004 (before /calls)
    EndpointRouteDefinition(key="transcripts", route_prefix="/calls/transcripts", import_path="app.api.v1.endpoints.transcripts", tags=('voip',)),  # M49.S01.T005
    EndpointRouteDefinition(key="voip", route_prefix="/calls", import_path="app.api.v1.endpoints.voip", tags=('voip',)),
    EndpointRouteDefinition(key="loyalty", route_prefix="/loyalty", import_path="app.api.v1.endpoints.loyalty", tags=('loyalty',)),
    EndpointRouteDefinition(key="meetings", route_prefix="/meetings", import_path="app.api.v1.endpoints.meetings", tags=('meetings',)),
    EndpointRouteDefinition(key="nps", route_prefix="/nps", import_path="app.api.v1.endpoints.nps", tags=('nps',)),
    EndpointRouteDefinition(key="mobile", route_prefix="/mobile", import_path="app.api.v1.endpoints.mobile", tags=('mobile',)),
    EndpointRouteDefinition(key="web_push_public", route_prefix="/public/push", import_path="app.api.v1.endpoints.web_push_public", tags=('mobile',)),  # M54.S01.T001 device receipts
    EndpointRouteDefinition(key="connect_push_public", route_prefix="/public/matrix-push", import_path="app.api.v1.endpoints.connect_push_public", tags=('mobile',)),  # M54.S01.T001 CONNECT push gateway
    EndpointRouteDefinition(key="api_portal", route_prefix="/developer", import_path="app.api.v1.endpoints.api_portal", tags=('developer-portal',)),
    EndpointRouteDefinition(key="containers", route_prefix="/containers", import_path="app.api.v1.endpoints.containers", tags=('containers',)),
    # consumer_complaints promoted to MODULE_DEFINITIONS - see above
    EndpointRouteDefinition(key="regulatory_certs", route_prefix="/regulatory-certs", import_path="app.api.v1.endpoints.regulatory_certs", tags=('regulatory-certs',)),
    EndpointRouteDefinition(key="dynamic_pricing", route_prefix="/dynamic-pricing", import_path="app.api.v1.endpoints.dynamic_pricing", tags=('dynamic-pricing',)),
    EndpointRouteDefinition(key="brand_assets", route_prefix="/brand-assets", import_path="app.api.v1.endpoints.brand_assets", tags=('brand-assets',)),
    EndpointRouteDefinition(key="market_intelligence", route_prefix="/market-intel", import_path="app.api.v1.endpoints.market_intelligence", tags=('market-intelligence',)),
    # iot promoted to MODULE_DEFINITIONS - see above
    EndpointRouteDefinition(key="copacking", route_prefix="/copacking", import_path="app.api.v1.endpoints.copacking", tags=('copacking',)),
    EndpointRouteDefinition(key="receipt_ocr", route_prefix="/receipt-ocr", import_path="app.api.v1.endpoints.receipt_ocr", tags=('receipt-ocr',)),
)

def iter_enabled_modules() -> Iterable[ModuleDefinition]:
    return (module for module in MODULE_DEFINITIONS if module.enabled)


def module_manifest() -> list[dict]:
    return [module.to_manifest() for module in MODULE_DEFINITIONS]


def registry_permission_codes() -> set[str]:
    return {code for module in MODULE_DEFINITIONS for code in module.permission_codes}


def permission_coverage_candidates(permission: str) -> set[str]:
    """Return permission codes that should satisfy a base module action."""
    if "." not in permission:
        return {permission}
    module, action = permission.split(".", 1)
    candidates = {permission}
    candidates.update(f"{module}.{alias}" for alias in SCOPED_PERMISSION_ACTION_ALIASES.get(action, ()))
    return candidates


def permission_is_covered(required_permission: str, granted_permissions: Iterable[str]) -> bool:
    """Treat scoped all/own permissions as satisfying their base action for visibility."""
    granted = set(granted_permissions)
    if "*" in granted or required_permission in granted:
        return True
    return bool(permission_coverage_candidates(required_permission) & granted)


def covered_registry_permission_codes(granted_permissions: Iterable[str]) -> set[str]:
    """Return registry permissions visible through exact or scoped permission grants."""
    granted = set(granted_permissions)
    return {
        required
        for required in registry_permission_codes()
        if permission_is_covered(required, granted)
    }


def permission_coverage_report(
    required_permissions: Iterable[str],
    granted_permissions: Iterable[str],
) -> dict[str, list[str]]:
    """Build a deterministic permission coverage report for drift/audit checks."""
    covered: list[str] = []
    missing: list[str] = []
    granted = set(granted_permissions)

    for permission in sorted(set(required_permissions)):
        if permission_is_covered(permission, granted):
            covered.append(permission)
        else:
            missing.append(permission)

    return {"covered": covered, "missing": missing}


# Endpoints reachable without an ERP session. Everything else registered through this
# registry requires an authenticated user (``get_current_user``) at the router level, so a
# route that forgets its own auth dependency is not left open. Keys are (path, method)
# relative to the API version prefix.
PUBLIC_ROUTES: frozenset[tuple[str, str]] = frozenset({
    ("/health", "GET"),
    ("/auth/login", "POST"),
    ("/auth/refresh", "POST"),
    ("/auth/2fa/required-setup", "POST"),            # pre-session TOTP enrolment (session token in body)
    ("/auth/2fa/required-setup/verify", "POST"),
    ("/auth/2fa/login-verify", "POST"),
    ("/auth/2fa/use-recovery-code", "POST"),
    ("/auth/2fa/resend-otp", "POST"),
    ("/ecosystem/artifacts/upload/{artifact_id}", "PUT"),     # M57.S03.T007: HMAC-signed single-use upload link (contract artifact_upload_grant)
    ("/ecosystem/artifacts/upload/{artifact_id}", "GET"),     # M60 INT-126: resumable upload offset (same signed link)
    ("/ecosystem/artifacts/upload/{artifact_id}/complete", "POST"),
    ("/ecosystem/artifacts/download/{artifact_id}", "GET"),   # M57.S03.T007: HMAC-signed, 5-minute link issued to signed-in staff
    ("/supplier-self/auth/login", "POST"),             # supplier sign-in (rate-limited, realm cookie)
    ("/supplier-self/auth/activate", "POST"),          # one-time set-password token (stored as a digest)
    ("/supplier-self/auth/logout", "POST"),
    ("/portal-self/auth/login", "POST"),               # distributor sign-in (rate-limited, realm cookie)
    ("/portal-self/auth/activate", "POST"),            # one-time set-password token (stored as a digest)
    ("/portal-self/auth/signup-request", "POST"),      # shop asks for an account (rate-limited per address; staff approve)
    ("/portal-self/auth/logout", "POST"),
    ("/portal-self/connect/otp/start", "POST"),       # M53 CONNECT phone sign-in: code to the number on record (rate-limited, no enumeration)
    ("/portal-self/connect/otp/verify", "POST"),      # single-use 5-minute code -> 2-minute Synapse JWT login
    ("/supplier-self/connect/otp/start", "POST"),     # M54.S02.T001 same phone sign-in for supplier contacts (s-<id>)
    ("/supplier-self/connect/otp/verify", "POST"),
    ("/integrations/mpesa/callback", "POST"),
    ("/integrations/mpesa/reversal-result", "POST"),   # Daraja Reversal result/timeout (shared-secret token + our own CheckoutRequestID)        # Safaricom Daraja callbacks (shared-secret token)
    ("/dealer-self/mpesa/stk-callback/{token}", "POST"),   # M60.G10b a dealer's Daraja callbacks: the secret address (token) is the credential
    ("/dealer-self/mpesa/c2b/{token}/validation", "POST"),
    ("/dealer-self/mpesa/c2b/{token}/confirmation", "POST"),
    ("/dealer-self/mpesa/company-c2b/validation", "POST"),   # the company Paybill (a dealer pays with its dealer code): shared callback secret
    ("/dealer-self/mpesa/company-c2b/confirmation", "POST"),
    ("/sales/mpesa/callback", "POST"),
    ("/moto-sales/mpesa/callback", "POST"),
    ("/whatsapp/webhook", "GET"),                    # Meta verify-token handshake
    ("/whatsapp/webhook", "POST"),                   # X-Hub-Signature-256 verified
    ("/webhooks/inbound/{endpoint_path:path}", "GET"),   # per-endpoint secret verified in handler
    ("/webhooks/inbound/{endpoint_path:path}", "POST"),
    ("/webhooks/inbound/{endpoint_path:path}", "PUT"),
    ("/traceability/blockchain/public/{qr_token}", "GET"),  # consumer QR verification
    ("/public/lead-forms/{slug}", "GET"),                # website lead form definition
    ("/public/lead-forms/{slug}/submit", "POST"),        # rate-limited, honeypot, consent (M36.S02.T001)
    ("/public/kb/search", "GET"),                        # published public help articles only (M36.S04.T005)
    ("/public/kb/articles/{slug}", "GET"),
    ("/public/kb/articles/{slug}/feedback", "POST"),     # rate-limited per keyed IP hash
    ("/public/kb/members/articles", "GET"),              # M46 KB access groups: portal realm cookie + access list
    ("/public/kb/members/articles/{slug}", "GET"),
    ("/public/cms/site/{key}/page", "GET"),              # M46 CMS: live versions of PUBLISHED pages only; members pages need portal access
    ("/public/cms/site/{key}/blog", "GET"),
    ("/public/cms/site/{key}/sitemap.xml", "GET"),
    ("/public/cms/site/{key}/robots.txt", "GET"),
    ("/public/cms/site/{key}/convert", "POST"),          # experiment conversion (analytics consent required)
    ("/public/cms/site/{key}/cta/{cta_key}/click", "POST"),
    ("/public/cms/media/{media_id}", "GET"),             # public media, or portal members on the access list
    ("/public/cms/media/{media_id}/file", "GET"),
    ("/public/cms/media/{media_id}/captions/{locale}", "GET"),
    ("/public/cms/media/{media_id}/view", "POST"),
    ("/public/cms/podcast/{show}.xml", "GET"),
    ("/public/cms/media/{media_id}/poster", "GET"),      # M47 poster frame: same access as the media
    ("/public/crm-workflow-hooks/{workflow_id}", "POST"),  # M47 bearer token (SHA-256 digest), rate-limited, event-id replay safe
    ("/public/video/{token}", "GET"),                    # M47 1-to-1 video message: token digest, expiry, revocation
    ("/public/video/{token}/view", "POST"),
    ("/public/video/{token}/file", "GET"),
    ("/public/lead-forms/{slug}/known", "POST"),          # M47 form shortening: field NAMES only, per-IP limited
    ("/public/slack/interactions", "POST"),               # M47 Slack-signed (v0 HMAC, 5 min); 503 NOT_CONFIGURED without a secret
    ("/public/web/tags", "GET"),                         # M47 event tag rules (selectors + event names only)
    ("/public/unsubscribe", "GET"),                      # HMAC-signed token from CRM e-mails
    ("/public/unsubscribe", "POST"),
    ("/public/calendar/{token}.ics", "GET"),             # personal revocable calendar feed token (M36.S01.T005)
    ("/public/documents/{token}", "GET"),                # shared quotation, expiring revocable token (M36.S03.T001)
    ("/public/documents/{token}/view", "POST"),          # view event, keyed-hash dedupe, no IP stored
    ("/public/documents/{token}/decision", "POST"),      # customer accept/decline, typed-name e-signature (M36.S04.T003)
    ("/public/documents/{token}/signer-code", "POST"),   # one-time code to an e-mail on file, 5/h per link (M41.S01.T002)
    ("/public/cards/{slug}", "GET"),                      # employee business card, live employee data, noindex, rate-limited (M42)
    ("/public/cards/{slug}.vcf", "GET"),                  # vCard of the same card
    ("/public/cards/{slug}/photo", "GET"),                # profile photo, only with recorded consent
    ("/public/lp/{slug}", "GET"),                         # landing page: visitor id → one variant, one view (M36.S05.T002)
    ("/public/lp/{slug}/convert", "POST"),                # lead form submission through the lead-capture rules
    ("/public/nps/{token}", "GET"),                       # one-time survey link: token is the credential (M40.S01.T001)
    ("/public/nps/{token}", "POST"),
    ("/integrations/oauth/callback", "GET"),
    ("/public/deal-plans/{token}", "GET"),               # shared mutual action plan (M43.S01.T010), revocable token
    ("/public/deal-plans/{token}/steps", "POST"),        # the customer ticks only customer-owned steps
    ("/public/mail-events/{provider}", "POST"),
    ("/public/web/consent", "POST"),                     # cookie-banner decision (M44.S01.T009); per-connection limit
    ("/public/web/collect", "POST"),                     # first-party events: stored only with analytics consent
    ("/public/web/identify", "POST"),                    # visitor ↔ e-mail only with marketing consent
    ("/public/web/forget", "POST"),                      # visitor's own erase request
    ("/public/assets/{doc_id}/{sig}", "GET"),             # DAM image for e-mail/social: HMAC-signed URL, approved+clean only (M45.S01.T024)
    ("/public/mcp", "POST"),                               # MCP server: Bearer personal access token with mcp.* scope (M45.S01.T022)
    ("/public/mcp", "GET"),
    ("/sso/status", "GET"),                                # staff SSO (M45.S01.T016): discovery state only
    ("/sso/start", "GET"),                                 # redirects to the IdP with state/nonce/PKCE
    ("/sso/callback", "GET"),                              # IdP redirect back: state single-use, ID token verified
    ("/public/pay/{token}", "GET"),                        # payment link page (M45.S01.T021): 256-bit token, expiry, revocation
    ("/public/pay/{token}/mpesa", "POST"),                 # STK push; settlement only from the Daraja callback
    ("/public/pay/{token}/card", "POST"),                  # M48.S01.T010 start hosted card checkout (Pesapal); amount bounded by open balance
    ("/public/card-ipn/pesapal", "GET"),                   # Pesapal IPN (unsigned): only re-queries GetTransactionStatus for our tracking ids
    ("/public/card-ipn/pesapal", "POST"),
    ("/public/card-ipn/flutterwave", "POST"),                # M52 R-E22 Flutterwave v3 webhook: verif-hash header, re-verified through the API
    ("/public/card-ipn/stripe", "POST"),                     # M60 Stripe webhook: Stripe-Signature HMAC + timestamp window, re-verified through the API
    ("/public/ecommerce/shopify/webhook", "POST"),         # M60 INT-080 X-Shopify-Hmac-Sha256 over the raw body
    ("/public/ecommerce/woocommerce/webhook", "POST"),     # M60 X-WC-Webhook-Signature over the raw body
    ("/public/card-ipn/return", "GET"),                    # payer return page; same verification
    ("/public/social/tiktok", "POST"),                     # TikTok-Signature HMAC, 300 s window, replay ignored (M48.S01.T005)
    ("/public/esign/docusign", "POST"),                    # DocuSign Connect HMAC over raw body, replay-keyed (M48.S01.T009)
    ("/public/esign/adobe-sign", "GET"),                   # Adobe X-AdobeSign-ClientId intent check/echo
    ("/public/esign/adobe-sign", "POST"),
    ("/public/consent-confirm", "GET"),                    # M48.S01.T022: HMAC-signed expiring token; GET validates only
    ("/public/consent-confirm", "POST"),                   # POST confirms PENDING -> SUBSCRIBED
    ("/public/calendar-hooks/google", "POST"),             # M49.S01.T002 channel-token digest + resource id + replay
    ("/public/calendar-hooks/microsoft", "POST"),          # Graph validationToken handshake / clientState + replay
    ("/public/calendar-hooks/microsoft/lifecycle", "POST"),
    ("/calls/cc/twilio/webhook", "POST"),                  # M49.S01.T004 X-Twilio-Signature HMAC-SHA1, replay-keyed
    ("/public/chat/sessions/{session_id}/actions/{action_id}", "POST"),   # M50.S01.T005 X-Chat-Token + signed-in customer
    ("/public/chat/sessions/{session_id}/feedback", "POST"),              # M50.S01.T006 X-Chat-Token (CSAT/CES)
    ("/sso/saml/metadata", "GET"),                                        # M50.S01.T010 SP metadata
    ("/sso/saml/start", "GET"),                                           # SP-initiated AuthnRequest
    ("/sso/saml/acs", "POST"),                                            # signed assertion, audience/recipient/time, InResponseTo, browser cookie, replay
    ("/public/crm-addin/auth/token", "POST"),                             # M50.S01.T011 PKCE code + verifier (hashed)
    ("/public/crm-addin/auth/refresh", "POST"),                           # rotating refresh token (hashed, reuse detection)
    ("/public/crm-addin/auth/revoke", "POST"),
    ("/public/crm-addin/thread", "GET"),                                  # bearer add-in token (scoped, short-lived)
    ("/public/crm-addin/whoami", "GET"),
    ("/public/visitor-verify/request", "POST"),            # M51.S01.T009 identical answers, per-IP/e-mail/visitor limits
    ("/public/visitor-verify/confirm", "POST"),            # hashed single-use token/code bound to visitor + session
    ("/public/visitor-verify/status", "POST"),
    ("/public/visitor-verify/revoke", "POST"),
    ("/public/push/receipt/{delivery_id}", "POST"),        # M54.S01.T001 service-worker receipt: per-push token, forward-only, same answer
    ("/public/matrix-push/public-key", "GET"),             # M54.S01.T001 CONNECT push: VAPID public key (public by design)
    ("/public/matrix-push/register", "POST"),              # Matrix access token checked with the homeserver (whoami)
    ("/public/matrix-push/unregister", "POST"),
    ("/public/media-files/{token}", "GET"),                # M51.S01.T010 HMAC-signed short-lived token, DB re-check
    ("/public/media-files/member/{cms_media_id}", "POST"), # portal cookie + CMS access list
    ("/public/brand-vault/webhook", "POST"),               # M60 Brand Vault signed event (HMAC, 5-minute window)
    ("/public/brand-vault/media/{vid}", "GET"),            # M60 bytes of a manager-approved (ACTIVE) version only
    ("/public/docs/{token}", "GET"),                       # shared sales document (M45.S01.T013): token, expiry, revocation
    ("/public/docs/{token}/view", "POST"),
    ("/public/docs/{token}/file", "GET"),                  # only APPROVED + malware-scan CLEAN files
    ("/public/survey/{token}", "GET"),                     # CSAT / CES / post-chat survey (M45.S01.T019), answered once
    ("/public/survey/{token}", "POST"),
    ("/public/data-sync/{sid}", "POST"),                   # webhook-triggered sync (M45.S01.T011): Bearer sync token
    ("/public/crm-addin/lookup", "GET"),                   # Outlook/Gmail add-in: Bearer token with crm.addin scope (M45.S01.T012)
    ("/public/crm-addin/log-email", "POST"),
    ("/public/crm-addin/note", "POST"),
    ("/public/crm-addin/task", "POST"),
    ("/public/crm-addin/templates", "GET"),
    ("/public/social/meta", "GET"),                      # Meta webhook verify (hub.verify_token) (M44.S01.T008)
    ("/public/social/meta", "POST"),                     # X-Hub-Signature-256 with META_APP_SECRET; fail closed; also Messenger/IG DMs (T013)
    ("/public/social/r/{slug}", "GET"),                  # tracked link of a comment-to-DM reply: counts the click, redirects (M56.S04.T001)
    ("/ops/job-heartbeats", "GET"),
    ("/voice-ai/sessions", "POST"),                      # voice-agent worker: VOICE_AI_TOKEN bearer, company from the dialled number (M56.S06.T001)
    ("/voice-ai/sessions/{sid}/turn", "POST"),           # company from the session id
    ("/voice-ai/sessions/{sid}/transfer", "POST"),
    ("/voice-ai/sessions/{sid}/callback", "POST"),
    ("/voice-ai/sessions/{sid}/end", "POST"),
    ("/voice-ai/attempts/{aid}/result", "POST"),         # campaign dial result from the worker (M56.S06.T002), company from the attempt id
    ("/voice-ai/attempts/{aid}/session", "POST"),        # the callee answered: open the flow session                      # monitoring sidecar: OPS_HEARTBEAT_TOKEN bearer, job names + timestamps only (M56.S05.T001)
    ("/public/sms/inbound/{token}", "POST"),             # carrier reply URL (secret path token): inbound SMS to the inbox, STOP/START (M56.S04.T002)
    ("/public/channels/{key}/messages", "POST"),         # custom channels API: Bearer channel token (M44.S01.T013)
    ("/public/channels/{key}/outbox", "GET"),
    ("/public/channels/{key}/outbox/ack", "POST"),
    ("/calls/provider/callback", "POST"),                # voice provider callbacks: secret token in the URL (M43.S01.T008)
    ("/public/t/o/{token}.gif", "GET"),                  # e-mail open pixel, HMAC token (M43.S01.T006)
    ("/public/t/c/{token}", "GET"),                      # click → only links stored with that message
    ("/public/t/optout", "POST"),                        # recipient stops tracking (signed unsubscribe token)
    ("/public/book/{slug}", "GET"),                      # booking page (M43.S01.T005): no host details exposed
    ("/public/book/{slug}/slots", "GET"),
    ("/public/book/{slug}", "POST"),                     # honeypot + per-IP-hash and per-page limits; host locks
    ("/public/book/manage/{token}", "GET"),              # visitor's one-time manage token (stored as SHA-256)
    ("/public/book/manage/{token}/cancel", "POST"),
    ("/public/book/manage/{token}/reschedule", "POST"),             # provider redirect: single-use state bound to the user (M43.S00.T004)
    ("/public/chat/sessions", "POST"),                    # website chat: honeypot + per-IP-hash limits (M36.S03.T005)
    ("/public/chat/sessions/{session_id}/messages", "POST"),   # X-Chat-Token header proves the visitor's chat
    ("/public/chat/sessions/{session_id}/messages", "GET"),
})


def _is_public_route(route: object, prefix: str) -> bool:
    if not isinstance(route, APIRoute):
        return False
    methods = set(route.methods or ()) - {"HEAD", "OPTIONS"}
    return bool(methods) and all((prefix + route.path, method) in PUBLIC_ROUTES for method in methods)


def _split_public_routes(router: APIRouter, prefix: str) -> tuple[APIRouter, APIRouter]:
    """Return (public, protected) routers holding the same route objects as ``router``."""
    public, protected = APIRouter(), APIRouter()
    for route in router.routes:
        (public if _is_public_route(route, prefix) else protected).routes.append(route)
    return public, protected


# M52 SE-2: every public router gets the shared limiter (per client address, per module prefix). The only exemption is the
# liveness probe (monitors poll it from one address; it touches no data). Signed provider callbacks are limited too: the
# quota is per address and generous, a flood is what it must stop. Keep this list in step with the SE-2 sweep test.
PUBLIC_RATE_LIMIT_PER_MIN = 600
PUBLIC_RATE_LIMIT_EXEMPT_PREFIXES = frozenset({"/health"})


def _public_limiter_deps(route_prefix: str) -> list:
    if route_prefix in PUBLIC_RATE_LIMIT_EXEMPT_PREFIXES:
        return []
    from app.core.rate_limit import limit_dep
    return [Depends(limit_dep(f"public:{route_prefix or '/'}", PUBLIC_RATE_LIMIT_PER_MIN))]


def _register_routes(
    api_router: APIRouter,
    definitions: Iterable[ModuleDefinition | EndpointRouteDefinition],
    *,
    environment: str,
) -> list[dict[str, str]]:
    from app.core.public_resolver import public_scope_dependency
    diagnostics: list[dict[str, str]] = []
    fail_fast = environment.lower() == "production"

    for definition in definitions:
        if not definition.enabled:
            diagnostics.append({"module": definition.key, "status": "disabled"})
            continue
        try:
            endpoint_module = import_module(definition.import_path)
            router = getattr(endpoint_module, "router")
            tags = getattr(definition, "tags", (definition.key,))
            if getattr(definition, "external_realm", False):
                api_router.include_router(endpoint_module.public, prefix=definition.route_prefix, tags=list(tags),
                                          dependencies=[*_public_limiter_deps(definition.route_prefix),
                                                        Depends(public_scope_dependency)])
                api_router.include_router(router, prefix=definition.route_prefix, tags=list(tags))
                diagnostics.append({"module": definition.key, "status": "registered"})
                continue
            from app.core.deps import get_current_user  # local import: deps imports settings only at call time

            public, protected = _split_public_routes(router, definition.route_prefix)
            if public.routes:   # M52.S01.T017: no staff session: bypass for the token/slug lookup, then pinned to the found row's company
                api_router.include_router(public, prefix=definition.route_prefix, tags=list(tags),
                                          dependencies=[*_public_limiter_deps(definition.route_prefix),
                                                        Depends(public_scope_dependency)])
            from app.core.route_guard import MODULE_GUARDS, READ_EXTRA, has_own_check, has_record_check, module_guard
            mods = MODULE_GUARDS.get(definition.route_prefix)
            if mods:  # routes without their own permission check get the module baseline; order is kept
                extra = READ_EXTRA.get(definition.route_prefix, ())
                guards = {flag: [Depends(module_guard(mods, extra, scoped_approval=flag))] for flag in (False, True)}
                router_deps = list(router.dependencies or [])
                guarded = APIRouter()
                for route in protected.routes:
                    if isinstance(route, APIRoute) and not has_own_check(route, router_deps):
                        guarded.add_api_route(
                            route.path, route.endpoint, methods=list(route.methods),
                            dependencies=[*route.dependencies, *guards[has_record_check(route)]],
                            response_model=route.response_model, status_code=route.status_code, tags=route.tags,
                            summary=route.summary, description=route.description, responses=route.responses,
                            response_description=route.response_description, deprecated=route.deprecated,
                            operation_id=route.operation_id, response_model_include=route.response_model_include,
                            response_model_exclude=route.response_model_exclude,
                            response_model_by_alias=route.response_model_by_alias,
                            response_model_exclude_unset=route.response_model_exclude_unset,
                            response_model_exclude_defaults=route.response_model_exclude_defaults,
                            response_model_exclude_none=route.response_model_exclude_none,
                            include_in_schema=route.include_in_schema, response_class=route.response_class,
                            name=route.name, callbacks=route.callbacks, openapi_extra=route.openapi_extra)
                    else:
                        guarded.routes.append(route)
                protected = guarded
            api_router.include_router(
                protected,
                prefix=definition.route_prefix,
                tags=list(tags),
                dependencies=[Depends(get_current_user)],
            )
            diagnostics.append({"module": definition.key, "status": "registered"})
        except Exception as exc:
            message = (
                f"Failed to register module '{definition.key}' from "
                f"{definition.import_path}: {exc}"
            )
            diagnostics.append(
                {
                    "module": definition.key,
                    "status": "failed",
                    "critical": str(definition.critical).lower(),
                    "error": message,
                }
            )
            if fail_fast:
                raise RuntimeError(message) from exc
            logger.exception(message)

    return diagnostics


def register_module_routes(
    api_router: APIRouter,
    *,
    environment: str,
) -> list[dict[str, str]]:
    """Register enabled core module routes from the backend-owned module registry."""
    return _register_routes(api_router, iter_enabled_modules(), environment=environment)


def register_endpoint_routes(
    api_router: APIRouter,
    *,
    environment: str,
) -> list[dict[str, str]]:
    """Register non-core endpoint routes from backend-owned route definitions."""
    return _register_routes(api_router, ENDPOINT_ROUTE_DEFINITIONS, environment=environment)
