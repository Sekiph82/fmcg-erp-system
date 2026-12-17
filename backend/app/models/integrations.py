"""
Integration framework models.
Covers: M-Pesa (full), CRM/E-commerce/IoT (placeholders),
barcode labels, and unified integration logging.
"""
from __future__ import annotations

import uuid
import enum
from sqlalchemy import (
    Column, String, Text, Numeric, Boolean, Integer, BigInteger,
    ForeignKey, Enum, DateTime, Date, UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import relationship

from app.db.base import Base, TimestampMixin


# ── Enums ─────────────────────────────────────────────────────────────────────

class IntegrationProvider(str, enum.Enum):
    MPESA = "MPESA"
    SHOPIFY = "SHOPIFY"
    WOOCOMMERCE = "WOOCOMMERCE"
    BARCODE = "BARCODE"
    IOT = "IOT"
    GENERIC = "GENERIC"
    # ── Marketing / AdTech ───────────────────────────────────────────────────
    META_ADS = "META_ADS"               # Meta Ads Manager (Facebook/Instagram)
    GOOGLE_ADS = "GOOGLE_ADS"           # Google Ads + Analytics
    TIKTOK_ADS = "TIKTOK_ADS"          # TikTok for Business
    SOCIAL_ANALYTICS = "SOCIAL_ANALYTICS"  # social listening / analytics tool
    ECOMMERCE_ANALYTICS = "ECOMMERCE_ANALYTICS"  # e-commerce analytics (GA4, etc.)


class IntegrationStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    ERROR = "ERROR"
    TESTING = "TESTING"


class IntegrationLogStatus(str, enum.Enum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    PENDING = "PENDING"
    RETRYING = "RETRYING"


class MpesaTxStatus(str, enum.Enum):
    PENDING = "PENDING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMEOUT = "TIMEOUT"
    REVERSED = "REVERSED"


class BarcodeFormat(str, enum.Enum):
    EAN13 = "EAN13"
    CODE128 = "CODE128"
    QR = "QR"


class SyncStatus(str, enum.Enum):
    SYNCED = "SYNCED"
    PENDING = "PENDING"
    FAILED = "FAILED"
    CONFLICT = "CONFLICT"


# ── Integration Config ────────────────────────────────────────────────────────

class IntegrationConfig(Base, TimestampMixin):
    """Stores per-provider integration settings (credentials masked in API responses)."""
    __tablename__ = "integration_configs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider = Column(Enum(IntegrationProvider), nullable=False, index=True)
    name = Column(String(100), nullable=False)          # e.g. "M-Pesa Production"
    environment = Column(String(20), nullable=False, default="sandbox")  # sandbox|production
    is_active = Column(Boolean, nullable=False, default=False)
    webhook_url = Column(String(500), nullable=True)    # our inbound callback URL
    settings_json = Column(Text, nullable=True)         # JSON with creds (never expose raw)
    status = Column(Enum(IntegrationStatus), nullable=False, default=IntegrationStatus.INACTIVE)
    last_tested_at = Column(DateTime(timezone=True), nullable=True)
    notes = Column(Text, nullable=True)


# ── Integration Log ───────────────────────────────────────────────────────────

class IntegrationLog(Base, TimestampMixin):
    """Unified audit log for all external integration calls and callbacks."""
    __tablename__ = "integration_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider = Column(Enum(IntegrationProvider), nullable=False, index=True)
    integration_type = Column(String(50), nullable=False)  # PAYMENT|CALLBACK|SYNC|SCAN|WEBHOOK
    endpoint = Column(String(500), nullable=True)
    request_payload = Column(Text, nullable=True)   # JSON string (sanitised)
    response_payload = Column(Text, nullable=True)  # JSON string
    status = Column(Enum(IntegrationLogStatus), nullable=False, default=IntegrationLogStatus.PENDING)
    error_message = Column(Text, nullable=True)
    retry_count = Column(Integer, nullable=False, default=0)
    duration_ms = Column(Integer, nullable=True)
    reference = Column(String(200), nullable=True, index=True)  # order_no, phone, etc.
    idempotency_key = Column(String(200), nullable=True, index=True)  # replay prevention


# ── Circuit breaker state (M60 INT-052) ──────────────────────────────────────

class IntegrationCircuit(Base, TimestampMixin):
    """Circuit breaker of one connector for one company: CLOSED (calls allowed), OPEN (refused until next_attempt_at) or
    HALF_OPEN (one probe call allowed). Tenant table; (company_id, connector) is unique."""
    __tablename__ = "integration_circuit_state"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    connector = Column(String(60), nullable=False)           # capability key, e.g. META_ADS
    state = Column(String(10), nullable=False, default="CLOSED")
    consecutive_failures = Column(Integer, nullable=False, default=0)
    trip_count = Column(Integer, nullable=False, default=0)  # consecutive trips without a success: the cooldown doubles
    opened_at = Column(DateTime(timezone=True), nullable=True)
    next_attempt_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)
    last_success_at = Column(DateTime(timezone=True), nullable=True)
    sla_alerted_at = Column(DateTime(timezone=True), nullable=True)


# ── Connector config versions (M60 INT-046) ───────────────────────────────────

class IntegrationConfigVersion(Base, TimestampMixin):
    """Every change of an installation's config / environment / connector version is kept, so it can be rolled back.
    config_json holds only non-secret settings and the credential reference; secrets live in the encrypted store."""
    __tablename__ = "integration_config_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    connector_code = Column(String(100), nullable=False, index=True)
    tenant_key = Column(String(100), nullable=False, default="default")
    version_no = Column(Integer, nullable=False)
    config_json = Column(Text, nullable=True)
    environment = Column(String(20), nullable=False, default="sandbox")
    installed_version = Column(String(40), nullable=False, default="1.0.0")
    reason = Column(String(200), nullable=True)
    created_by_id = Column(UUID(as_uuid=True), nullable=True)


# ── Usage metering, cost ledger and volume reconciliation (M60 INT-053/054/056) ───────────────────────────────

class IntegrationUsage(Base, TimestampMixin):
    """Per connector and day: calls, rows moved, bytes and errors (tenant table; (company, connector, day) unique)."""
    __tablename__ = "integration_usage"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    connector = Column(String(60), nullable=False)
    day = Column(Date, nullable=False)
    calls = Column(Integer, nullable=False, default=0)
    rows = Column(Integer, nullable=False, default=0)
    bytes = Column(BigInteger, nullable=False, default=0)
    errors = Column(Integer, nullable=False, default=0)
    runs = Column(Integer, nullable=False, default=0, server_default="0")   # console runs (business operations), apart from calls


class IntegrationCostEntry(Base, TimestampMixin):
    """Central cost ledger: one row per billed API cost (SMS, image generation, ...). AI usage and ad spend are read from their own
    tables by the cost report, so they are never double counted here."""
    __tablename__ = "integration_cost_ledger"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    connector = Column(String(60), nullable=False, index=True)
    source = Column(String(20), nullable=False)               # sms | image | voice | api | other
    amount = Column(Numeric(16, 6), nullable=False)
    currency = Column(String(3), nullable=False, default="USD")
    reference = Column(String(200), nullable=True)     # the provider's bill id; one ledger row per (company, connector, source, reference)
    occurred_at = Column(DateTime(timezone=True), nullable=False)
    basis = Column(String(10), nullable=False, default="actual", server_default="actual")   # actual (provider figure) | estimated (ERP)


class IntegrationReconciliation(Base, TimestampMixin):
    """Applied-volume reconciliation: what the ERP sent to a target against what the target acknowledged."""
    __tablename__ = "integration_reconciliation"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    connector = Column(String(60), nullable=False, index=True)
    period_start = Column(DateTime(timezone=True), nullable=False)
    period_end = Column(DateTime(timezone=True), nullable=False)
    sent = Column(Integer, nullable=False)
    acknowledged = Column(Integer, nullable=False)
    difference = Column(Integer, nullable=False)
    status = Column(String(10), nullable=False)               # MATCHED | MISMATCH
    detail = Column(Text, nullable=True)


# ── M-Pesa Transaction (Integration layer) ───────────────────────────────────

class IntegrationMpesaTransaction(Base, TimestampMixin):
    """
    Full M-Pesa Daraja transaction record for the integration module.
    More complete than the sales-linked MpesaTransaction; can link to any entity.
    """
    __tablename__ = "integration_mpesa_transactions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    phone_number = Column(String(20), nullable=False, index=True)
    amount = Column(Numeric(16, 4), nullable=False)
    currency = Column(String(10), nullable=False, default="KES")
    merchant_reference = Column(String(200), nullable=False)   # AccountReference in STK Push
    checkout_request_id = Column(String(200), nullable=True, index=True, unique=True)
    # own audit A06: CheckoutRequestIDs of earlier pushes of a retried transaction (a late callback of the first prompt still matches)
    previous_checkout_ids = Column(ARRAY(String(200)), nullable=False, default=list, server_default=text("'{}'::varchar[]"))
    merchant_request_id = Column(String(200), nullable=True)
    mpesa_receipt_number = Column(String(100), nullable=True, index=True)  # on success

    # Generic entity link (e.g. so_id, invoice_id, local_cost_id)
    related_entity_type = Column(String(50), nullable=True)    # "sales_order" | "invoice" | "local_cost"
    related_entity_id = Column(UUID(as_uuid=True), nullable=True, index=True)

    status = Column(Enum(MpesaTxStatus, name="integrations_mpesatxstatus"), nullable=False, default=MpesaTxStatus.PENDING)

    # Raw Daraja payloads (stored for full traceability)
    request_payload = Column(Text, nullable=True)   # STK Push request body
    response_payload = Column(Text, nullable=True)  # STK Push API response
    callback_payload = Column(Text, nullable=True)  # Daraja callback body

    error_message = Column(Text, nullable=True)
    result_code = Column(Integer, nullable=True)
    result_description = Column(Text, nullable=True)

    retry_count = Column(Integer, nullable=False, default=0)
    initiated_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # M57.S01.T006 (E9): this table is the one STK ledger. `integration` rows are written here (payment links); `sales_order`
    # and `van_sales` rows are mirrored by a database trigger from their channel tables (source_id = that row) and are
    # read-only here: the integration paths (callback, retry, status query, reconcile job) act only on `integration` rows.
    channel = Column(String(20), nullable=False, server_default="integration", default="integration")
    source_id = Column(UUID(as_uuid=True), nullable=True)

    initiated_by = relationship("User")


# ── CRM Customer Mapping ──────────────────────────────────────────────────────

class CrmCustomerMapping(Base, TimestampMixin):
    """Maps internal Customer to external CRM contact/lead records."""
    __tablename__ = "crm_customer_mappings"
    __table_args__ = (
        UniqueConstraint("customer_id", "crm_provider", name="uq_crm_customer_provider"),
        # one ERP customer per external customer (Shopify buyer ids are linked on first order)
        UniqueConstraint("crm_provider", "external_crm_id", name="uq_crm_customer_mappings_provider_external"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    customer_id = Column(UUID(as_uuid=True), ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True)
    crm_provider = Column(String(100), nullable=False)   # "SHOPIFY": the platform whose buyer id this row links
    external_crm_id = Column(String(200), nullable=False)
    sync_status = Column(Enum(SyncStatus), nullable=False, default=SyncStatus.PENDING)
    sync_direction = Column(String(20), nullable=False, default="BIDIRECTIONAL")  # PUSH|PULL|BIDIRECTIONAL
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    metadata_json = Column(Text, nullable=True)          # extra CRM-specific fields (JSON)

    customer = relationship("Customer")


# ── E-commerce Mappings ───────────────────────────────────────────────────────

class EcommerceOrderMapping(Base, TimestampMixin):
    """Maps external platform orders to internal SalesOrders."""
    __tablename__ = "ecommerce_order_mappings"
    __table_args__ = (
        UniqueConstraint("source_platform", "external_order_id", name="uq_ecommerce_order_mappings_platform_order"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_platform = Column(String(50), nullable=False, index=True)  # SHOPIFY|WOOCOMMERCE|etc.
    external_order_id = Column(String(200), nullable=False)
    external_order_no = Column(String(200), nullable=True)
    so_id = Column(UUID(as_uuid=True), ForeignKey("sales_orders.id", ondelete="SET NULL"), nullable=True, index=True)
    sync_status = Column(Enum(SyncStatus), nullable=False, default=SyncStatus.PENDING)
    raw_payload = Column(Text, nullable=True)            # original order JSON from platform
    error_message = Column(Text, nullable=True)
    last_sync_at = Column(DateTime(timezone=True), nullable=True)

    so = relationship("SalesOrder")


class EcommerceProductMapping(Base, TimestampMixin):
    """Maps external platform products to internal Products."""
    __tablename__ = "ecommerce_product_mappings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_platform = Column(String(50), nullable=False, index=True)
    external_product_id = Column(String(200), nullable=False)
    external_sku = Column(String(200), nullable=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True, index=True)
    sync_status = Column(Enum(SyncStatus), nullable=False, default=SyncStatus.PENDING)
    last_sync_at = Column(DateTime(timezone=True), nullable=True)

    product = relationship("Product")


# ── Machine / IoT Events ──────────────────────────────────────────────────────

class MachineEvent(Base, TimestampMixin):
    """Incoming event from a production machine or IoT sensor."""
    __tablename__ = "machine_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    machine_id = Column(String(100), nullable=False, index=True)   # device identifier
    machine_name = Column(String(255), nullable=True)
    event_type = Column(String(50), nullable=False)  # COUNTER|STATUS|ALARM|SPEED|TEMPERATURE|CUSTOM
    value_str = Column(String(200), nullable=True)   # raw string value
    value_numeric = Column(Numeric(18, 4), nullable=True)
    unit = Column(String(20), nullable=True)         # pcs, rpm, °C, %
    production_order_id = Column(UUID(as_uuid=True), ForeignKey("production_orders.id", ondelete="SET NULL"), nullable=True, index=True)
    received_at = Column(DateTime(timezone=True), nullable=True)   # timestamp from device
    raw_payload = Column(Text, nullable=True)         # original JSON/string from device

    production_order = relationship("ProductionOrder")


# ── Barcode Labels ────────────────────────────────────────────────────────────

class BarcodeLabel(Base, TimestampMixin):
    """Generated barcode record for products, lots, or warehouse locations."""
    __tablename__ = "barcode_labels"
    __table_args__ = (UniqueConstraint("entity_type", "entity_id", name="uq_barcode_entity"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entity_type = Column(String(50), nullable=False)      # PRODUCT | LOT | LOCATION | MATERIAL
    entity_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    entity_name = Column(String(255), nullable=True)       # denormalized for label printing
    barcode_value = Column(String(200), nullable=False, unique=True, index=True)
    barcode_format = Column(Enum(BarcodeFormat), nullable=False, default=BarcodeFormat.CODE128)
    label_template = Column(String(100), nullable=True, default="standard")
    print_count = Column(Integer, nullable=False, default=0)
    last_printed_at = Column(DateTime(timezone=True), nullable=True)


class ConnectorStatus(str, enum.Enum):
    ACTIVE = "active"
    BETA = "beta"
    COMING_SOON = "coming_soon"
    DEPRECATED = "deprecated"


class PluginInstallStatus(str, enum.Enum):
    INSTALLED = "installed"
    DISABLED = "disabled"
    UPDATE_AVAILABLE = "update_available"
    UNINSTALLED = "uninstalled"
    ERROR = "error"


class PluginLifecycleAction(str, enum.Enum):
    INSTALL = "install"
    ENABLE = "enable"
    DISABLE = "disable"
    UNINSTALL = "uninstall"
    UPDATE = "update"
    CONFIGURE = "configure"
    TEST = "test"


class ConnectorRegistry(Base, TimestampMixin):
    """Marketplace registry of all available / planned integration connectors."""
    __tablename__ = "integration_connector_registry"

    connector_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    connector_code = Column(String(100), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    category = Column(String(100), nullable=False)        # Payment | Communication | ERP | IoT | E-Commerce | Logistics | Analytics
    description = Column(Text, nullable=True)
    icon_emoji = Column(String(10), nullable=True)
    auth_type = Column(String(50), nullable=True)         # API_KEY | OAUTH2 | WEBHOOK | BASIC
    docs_url = Column(String(500), nullable=True)
    status = Column(Enum(ConnectorStatus), nullable=False, default=ConnectorStatus.COMING_SOON)
    is_configured = Column(Boolean, default=False)        # updated when IntegrationConfig exists
    config_guide = Column(Text, nullable=True)
    current_version = Column(String(40), nullable=False, default="1.0.0")
    module_key = Column(String(100), nullable=True, index=True)
    dependency_codes = Column(Text, nullable=True)         # JSON list of connector codes
    required_permissions = Column(Text, nullable=True)     # JSON list like integrations.view
    supports_tenant_config = Column(Boolean, nullable=False, default=True)
    is_core = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=True)

    installations = relationship("PluginInstallation", back_populates="connector")


class PluginInstallation(Base, TimestampMixin):
    """Governed marketplace installation state for a connector/module."""
    __tablename__ = "integration_plugin_installations"
    __table_args__ = (
        UniqueConstraint("connector_code", "tenant_key", name="uq_plugin_install_connector_tenant"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    connector_id = Column(UUID(as_uuid=True), ForeignKey("integration_connector_registry.connector_id", ondelete="SET NULL"), nullable=True, index=True)
    connector_code = Column(String(100), nullable=False, index=True)
    tenant_key = Column(String(100), nullable=False, default="default", index=True)
    installed_version = Column(String(40), nullable=False, default="1.0.0")
    status = Column(Enum(PluginInstallStatus), nullable=False, default=PluginInstallStatus.INSTALLED, index=True)
    environment = Column(String(20), nullable=False, default="sandbox")
    config_json = Column(Text, nullable=True)
    installed_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    installed_at = Column(DateTime(timezone=True), nullable=True)
    disabled_at = Column(DateTime(timezone=True), nullable=True)
    last_updated_at = Column(DateTime(timezone=True), nullable=True)
    notes = Column(Text, nullable=True)

    connector = relationship("ConnectorRegistry", back_populates="installations")
    installed_by = relationship("User", foreign_keys=[installed_by_id])
    lifecycle_events = relationship("PluginLifecycleEvent", back_populates="installation", cascade="all, delete-orphan")


class PluginLifecycleEvent(Base, TimestampMixin):
    """Audit trail for marketplace lifecycle changes."""
    __tablename__ = "integration_plugin_lifecycle_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    installation_id = Column(UUID(as_uuid=True), ForeignKey("integration_plugin_installations.id", ondelete="CASCADE"), nullable=True, index=True)
    connector_code = Column(String(100), nullable=False, index=True)
    tenant_key = Column(String(100), nullable=False, default="default", index=True)
    action = Column(Enum(PluginLifecycleAction), nullable=False)
    previous_status = Column(String(40), nullable=True)
    new_status = Column(String(40), nullable=True)
    actor_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    message = Column(Text, nullable=True)
    metadata_json = Column(Text, nullable=True)

    installation = relationship("PluginInstallation", back_populates="lifecycle_events")
    actor = relationship("User", foreign_keys=[actor_id])
