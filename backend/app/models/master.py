import uuid
from sqlalchemy import (
    Column, String, Text, Numeric, Boolean, Integer, ForeignKey, Enum, Date,
    CheckConstraint,
    DateTime,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
import enum


class SupplierPaymentMethod(str, enum.Enum):
    BANK = "bank"
    CASH = "cash"
    MPESA = "mpesa"


class SupplierQualificationStatus(str, enum.Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    CONDITIONAL = "CONDITIONAL"
    SUSPENDED = "SUSPENDED"
    REJECTED = "REJECTED"


class SupplierRiskLevel(str, enum.Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"

from app.db.base import Base, TimestampMixin


class UnitOfMeasure(str, enum.Enum):
    PCS = "PCS"
    KG = "KG"
    G = "G"
    L = "L"
    ML = "ML"
    BOX = "BOX"
    CARTON = "CARTON"
    PALLET = "PALLET"


class ProductCategory(str, enum.Enum):
    FOOD = "FOOD"
    BEVERAGE = "BEVERAGE"
    PERSONAL_CARE = "PERSONAL_CARE"
    HOUSEHOLD = "HOUSEHOLD"
    OTHER = "OTHER"


class MaterialType(str, enum.Enum):
    RAW = "RAW"
    PACKAGING = "PACKAGING"
    SEMI_FINISHED = "SEMI_FINISHED"
    CONSUMABLE = "CONSUMABLE"


class WarehouseType(str, enum.Enum):
    FINISHED_GOODS = "FINISHED_GOODS"
    RAW_MATERIAL = "RAW_MATERIAL"
    TRANSIT = "TRANSIT"
    RETURNS = "RETURNS"


class Supplier(Base, TimestampMixin):
    __tablename__ = "suppliers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = Column(String(50), unique=True, nullable=False, index=True)
    name = Column(String(255), nullable=False)
    contact_person = Column(String(255), nullable=True)
    email = Column(String(255), nullable=True)
    phone = Column(String(50), nullable=True)
    address = Column(Text, nullable=True)
    city = Column(String(100), nullable=True)
    country = Column(String(100), nullable=True)
    tax_id = Column(String(100), nullable=True)
    payment_terms_days = Column(Integer, default=30, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    lead_time_days = Column(Integer, default=0, nullable=False)
    is_preferred = Column(Boolean, default=False, nullable=False)
    performance_score = Column(Numeric(5, 2), nullable=True)
    compliance_notes = Column(Text, nullable=True)
    preferred_payment_method = Column(Enum(SupplierPaymentMethod), nullable=True)
    mpesa_phone_number = Column(String(20), nullable=True)
    supplier_category = Column(String(100), nullable=True, index=True)
    qualification_status = Column(Enum(SupplierQualificationStatus), nullable=True, index=True)
    risk_level = Column(Enum(SupplierRiskLevel), nullable=True, index=True)
    approved_from = Column(Date, nullable=True)
    approved_until = Column(Date, nullable=True)
    approved_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)

    materials = relationship("Material", back_populates="supplier")
    approved_by = relationship("User", foreign_keys=[approved_by_id])


class Product(Base, TimestampMixin):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint(
            "minimum_run_qty IS NULL OR minimum_run_qty > 0",
            name="ck_products_minimum_run_qty_positive",
        ),
        CheckConstraint(
            "standard_cost_currency IS NULL OR (length(standard_cost_currency) = 3 AND standard_cost_currency = upper(standard_cost_currency))",
            name="ck_products_standard_cost_currency_iso3",
        ).ddl_if(dialect=("sqlite", "mysql")),
        CheckConstraint(
            "standard_cost_currency IS NULL OR standard_cost_currency ~ '^[A-Z]{3}$'",
            name="ck_products_standard_cost_currency_iso3",
        ).ddl_if(dialect="postgresql"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sku = Column(String(100), unique=True, nullable=False, index=True)
    barcode = Column(String(100), unique=True, nullable=True, index=True)
    # KRA eTIMS: item code from item registration, KRA item classification code, tax type A-E (M41.S01.T003)
    etims_item_code = Column(String(30), nullable=True)
    etims_item_class_code = Column(String(20), nullable=True)
    etims_tax_type = Column(String(2), nullable=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    category = Column(Enum(ProductCategory), nullable=False)
    uom = Column(Enum(UnitOfMeasure), nullable=False, default=UnitOfMeasure.PCS)
    units_per_carton = Column(Integer, default=1, nullable=False)
    weight_kg = Column(Numeric(10, 3), nullable=True)
    shelf_life_days = Column(Integer, nullable=True)
    reorder_point = Column(Numeric(12, 3), default=0, nullable=False)
    # Optional production batch floor, expressed in the product's UOM.
    minimum_run_qty = Column(Numeric(12, 3), nullable=True)
    standard_cost = Column(Numeric(14, 4), nullable=True)
    # Currency is explicit so MPS never treats an unlabelled cost as company-base currency.
    standard_cost_currency = Column(String(3), nullable=True)
    selling_price = Column(Numeric(14, 4), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)

    stocks = relationship("Stock", back_populates="product")


class Material(Base, TimestampMixin):
    __tablename__ = "materials"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = Column(String(100), unique=True, nullable=False, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    material_type = Column(Enum(MaterialType), nullable=False)
    uom = Column(Enum(UnitOfMeasure), nullable=False, default=UnitOfMeasure.KG)
    weight_kg = Column(Numeric(10, 3), nullable=True)
    reorder_point = Column(Numeric(12, 3), default=0, nullable=False)
    minimum_order_qty = Column(Numeric(12, 3), default=0, nullable=False)
    standard_cost = Column(Numeric(14, 4), nullable=True)
    lead_time_days = Column(Integer, default=0, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)

    supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)
    supplier = relationship("Supplier", back_populates="materials")

    stocks = relationship("Stock", back_populates="material")


class Warehouse(Base, TimestampMixin):
    __tablename__ = "warehouses"
    # The branch/company pair guard is installed by migration 20261028_0017.
    # SQLAlchemy's ondelete validator rejects PostgreSQL's column-specific SET
    # NULL form, so migration 20261028_0017 owns this exact FK definition.

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = Column(String(50), unique=True, nullable=False, index=True)
    name = Column(String(255), nullable=False)
    warehouse_type = Column(Enum(WarehouseType), nullable=False)
    address = Column(Text, nullable=True)
    city = Column(String(100), nullable=True)
    country = Column(String(100), nullable=True)
    capacity_sqm = Column(Numeric(10, 2), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)

    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    branch_id  = Column(UUID(as_uuid=True), ForeignKey("branches.id",  ondelete="SET NULL"), nullable=True)

    stocks = relationship("Stock", back_populates="warehouse")
    movements_from = relationship("StockMovement", foreign_keys="StockMovement.source_warehouse_id", back_populates="source_warehouse")
    movements_to = relationship("StockMovement", foreign_keys="StockMovement.destination_warehouse_id", back_populates="destination_warehouse")


from sqlalchemy import event as _event, text as _text   # noqa: E402


@_event.listens_for(Warehouse, "before_insert")
def _warehouse_company_from_branch(mapper, connection, target):
    """M52.S01.T017: a warehouse given only a branch belongs to the branch's company (the composite branch/company FK demands it),
    not to whatever company happens to be active."""
    if target.company_id is None and target.branch_id is not None:
        target.company_id = connection.execute(_text("SELECT company_id FROM branches WHERE id = :b"), {"b": target.branch_id}).scalar()
