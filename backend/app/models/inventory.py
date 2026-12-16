import uuid
from datetime import date
from sqlalchemy import Column, String, Numeric, Integer, ForeignKey, Enum, Date, Text, Boolean, DateTime, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
import enum
from datetime import datetime, timezone

from app.db.base import Base, TimestampMixin
from app.models.finance import OperationalPostingStatus


class InventoryValuationMethod(str, enum.Enum):
    FIFO         = "FIFO"
    WEIGHTED_AVG = "WEIGHTED_AVG"
    STANDARD     = "STANDARD"


class MovementType(str, enum.Enum):
    RECEIPT = "RECEIPT"           # Goods received from supplier
    ISSUE = "ISSUE"               # Goods issued for production/sale
    TRANSFER = "TRANSFER"         # Warehouse transfer
    ADJUSTMENT = "ADJUSTMENT"     # Manual adjustment
    RETURN = "RETURN"             # Customer/supplier return
    WRITE_OFF = "WRITE_OFF"       # Expired/damaged write-off


class StockType(str, enum.Enum):
    PRODUCT = "PRODUCT"
    MATERIAL = "MATERIAL"


class Stock(Base, TimestampMixin):
    """Current on-hand stock per warehouse, per product/material, per lot."""
    __tablename__ = "stocks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    stock_type = Column(Enum(StockType), nullable=False)

    warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="RESTRICT"), nullable=True)
    lot_id = Column(UUID(as_uuid=True), ForeignKey("lots.id", ondelete="RESTRICT"), nullable=True)

    quantity_on_hand = Column(Numeric(14, 3), default=0, nullable=False)
    quantity_reserved = Column(Numeric(14, 3), default=0, nullable=False)
    quantity_available = Column(Numeric(14, 3), default=0, nullable=False)
    is_blocked = Column(Boolean, default=False, nullable=False)
    location_id = Column(UUID(as_uuid=True), ForeignKey("storage_locations.id", ondelete="SET NULL"), nullable=True, index=True)

    warehouse = relationship("Warehouse", back_populates="stocks")
    product = relationship("Product", back_populates="stocks")
    material = relationship("Material", back_populates="stocks")
    lot = relationship("Lot", back_populates="stocks")


class Lot(Base, TimestampMixin):
    """Batch / lot tracking."""
    __tablename__ = "lots"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lot_number = Column(String(100), nullable=False, index=True)
    batch_number = Column(String(100), nullable=True)
    manufacture_date = Column(Date, nullable=True)
    expiry_date = Column(Date, nullable=True)
    is_quarantine = Column(Boolean, default=False, nullable=False)
    # M60 (feed entity lot): supplier-CoA retest date, true while held because it was reached, and the QC state FormuLab reads
    retest_date = Column(Date, nullable=True)
    retest_overdue = Column(Boolean, default=False, nullable=False, server_default="false")
    qc_status = Column(String(12), default="released", nullable=False, server_default="released")   # released|quarantine|rejected|pending
    notes = Column(Text, nullable=True)

    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="RESTRICT"), nullable=True)
    supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)

    stocks = relationship("Stock", back_populates="lot")
    movements = relationship("StockMovement", back_populates="lot")


class StockMovement(Base, TimestampMixin):
    """Every quantity change is recorded here as an immutable ledger entry."""
    __tablename__ = "stock_movements"
    __table_args__ = (
        Index("ix_stock_movements_posting_batch_id", "posting_batch_id"),
        Index("ix_stock_movements_journal_entry_id", "journal_entry_id"),
        Index("ix_stock_movements_accounting_status", "accounting_status"),
        Index("ix_stock_movements_accounting_scan", "movement_date", "stock_type", "movement_type"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reference_number = Column(String(100), nullable=False, index=True)
    movement_type = Column(Enum(MovementType), nullable=False)
    stock_type = Column(Enum(StockType), nullable=False)
    movement_date = Column(Date, nullable=False)

    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="RESTRICT"), nullable=True)
    lot_id = Column(UUID(as_uuid=True), ForeignKey("lots.id", ondelete="RESTRICT"), nullable=True)

    source_warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=True)
    destination_warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=True)
    source_location_id = Column(UUID(as_uuid=True), ForeignKey("storage_locations.id", ondelete="SET NULL"), nullable=True)
    destination_location_id = Column(UUID(as_uuid=True), ForeignKey("storage_locations.id", ondelete="SET NULL"), nullable=True)
    source_handling_unit_id = Column(UUID(as_uuid=True), ForeignKey("wms_handling_units.id", ondelete="SET NULL"), nullable=True)
    destination_handling_unit_id = Column(UUID(as_uuid=True), ForeignKey("wms_handling_units.id", ondelete="SET NULL"), nullable=True)

    quantity = Column(Numeric(14, 3), nullable=False)
    unit_cost = Column(Numeric(14, 4), nullable=True)
    total_cost = Column(Numeric(16, 4), nullable=True)
    posting_batch_id = Column(UUID(as_uuid=True), ForeignKey("accounting_posting_batches.id", ondelete="SET NULL"),
                              nullable=True)
    journal_entry_id = Column(UUID(as_uuid=True), ForeignKey("journal_entries.id", ondelete="SET NULL"), nullable=True)
    accounting_status = Column(Enum(OperationalPostingStatus, name="operational_posting_status"), nullable=True)
    valuation_method = Column(String(40), nullable=True)
    valuation_amount = Column(Numeric(18, 4), nullable=True)
    valuation_currency = Column(String(10), nullable=True)
    posting_error = Column(Text, nullable=True)

    notes = Column(Text, nullable=True)
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    idempotency_key = Column(String(64), unique=True, nullable=True)   # client key: a replayed transfer moves stock once (M48.S01.T018)
    # M57.S01.T009: set on a reversal (storno) row; the ledger is immutable (DB trigger), a movement is reversed at most once.
    reversal_of_id = Column(UUID(as_uuid=True), ForeignKey("stock_movements.id", ondelete="RESTRICT"), nullable=True, unique=True)

    lot = relationship("Lot", back_populates="movements")
    source_warehouse = relationship("Warehouse", foreign_keys=[source_warehouse_id], back_populates="movements_from")
    destination_warehouse = relationship("Warehouse", foreign_keys=[destination_warehouse_id], back_populates="movements_to")
    source_location = relationship("StorageLocation", foreign_keys=[source_location_id])
    destination_location = relationship("StorageLocation", foreign_keys=[destination_location_id])
    source_handling_unit = relationship("HandlingUnit", foreign_keys=[source_handling_unit_id])
    destination_handling_unit = relationship("HandlingUnit", foreign_keys=[destination_handling_unit_id])
    created_by = relationship("User")
    posting_batch = relationship("AccountingPostingBatch", foreign_keys=[posting_batch_id])
    journal_entry = relationship("JournalEntry", foreign_keys=[journal_entry_id])


# ── M57.S01.T016: one definition of physical / reserved / quarantine / available ───────────────────────────────

def stock_quantities(on_hand, reserved, blocked: bool, lot_quarantine: bool) -> dict:
    """physical = on hand; reserved = allocated to orders; quarantine = all of it when the row is blocked or its lot is in
    quarantine; available = max(physical - reserved - quarantine, 0) (contract v1 stock_balance). The database trigger
    `stocks_available` (migration 20261207_0098) applies the same rule to every writer; this mirror keeps loaded rows in step."""
    from decimal import Decimal
    physical = Decimal(on_hand or 0)
    reserved = Decimal(reserved or 0)
    quarantine = physical if (blocked or lot_quarantine) else Decimal("0")
    return {"physical": physical, "reserved": reserved, "quarantine": quarantine,
            "available": max(physical - reserved - quarantine, Decimal("0"))}


def _sync_available(mapper, connection, target):
    from sqlalchemy import select as _select
    lot_q = bool(target.lot_id and connection.execute(_select(Lot.is_quarantine).where(Lot.id == target.lot_id)).scalar())
    target.quantity_available = stock_quantities(target.quantity_on_hand, target.quantity_reserved, target.is_blocked, lot_q)["available"]


# ── Serial Number Tracking ────────────────────────────────────────────────────

class SerialStatus(str, enum.Enum):
    IN_STOCK = "IN_STOCK"
    SOLD = "SOLD"
    SCRAPPED = "SCRAPPED"
    IN_REPAIR = "IN_REPAIR"
    RETURNED = "RETURNED"


class SerialNumber(Base, TimestampMixin):
    """Per-unit serial number tracking for high-value or regulated items."""
    __tablename__ = "serial_numbers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    serial_no = Column(String(100), unique=True, nullable=False, index=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    lot_id = Column(UUID(as_uuid=True), ForeignKey("lots.id", ondelete="SET NULL"), nullable=True)
    warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="SET NULL"), nullable=True)
    status = Column(Enum(SerialStatus), nullable=False, default=SerialStatus.IN_STOCK)
    warranty_expiry = Column(Date, nullable=True)
    notes = Column(Text, nullable=True)
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    product = relationship("Product")
    lot = relationship("Lot")
    warehouse = relationship("Warehouse")
    created_by = relationship("User", foreign_keys=[created_by_id])
    movements = relationship("SerialMovement", back_populates="serial",
                             cascade="all, delete-orphan", order_by="SerialMovement.created_at")


class SerialMovement(Base, TimestampMixin):
    """Immutable audit trail of every status/location change for a serial number."""
    __tablename__ = "serial_movements"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    serial_id = Column(UUID(as_uuid=True), ForeignKey("serial_numbers.id", ondelete="CASCADE"), nullable=False)
    from_status = Column(Enum(SerialStatus), nullable=True)
    to_status = Column(Enum(SerialStatus), nullable=False)
    from_warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="SET NULL"), nullable=True)
    to_warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="SET NULL"), nullable=True)
    reference_type = Column(String(50), nullable=True)   # RECEIPT / DISPATCH / ADJUSTMENT / RETURN
    reference_no = Column(String(100), nullable=True)
    moved_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    serial = relationship("SerialNumber", back_populates="movements")
    from_warehouse = relationship("Warehouse", foreign_keys=[from_warehouse_id])
    to_warehouse = relationship("Warehouse", foreign_keys=[to_warehouse_id])
    moved_by = relationship("User", foreign_keys=[moved_by_id])


# ── Cost Layers (FIFO / WAC valuation) ───────────────────────────────────────

class CostLayer(Base, TimestampMixin):
    """
    One record per goods receipt event per product/material.
    FIFO valuation consumes layers in receipt_date order.
    WAC uses all active layers to compute weighted average.
    """
    __tablename__ = "cost_layers"

    id              = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    stock_type      = Column(Enum(StockType), nullable=False)
    product_id      = Column(UUID(as_uuid=True), ForeignKey("products.id",  ondelete="RESTRICT"), nullable=True)
    material_id     = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="RESTRICT"), nullable=True)
    lot_id          = Column(UUID(as_uuid=True), ForeignKey("lots.id",      ondelete="SET NULL"),  nullable=True)
    warehouse_id    = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="SET NULL"), nullable=True)
    movement_id     = Column(UUID(as_uuid=True), ForeignKey("stock_movements.id", ondelete="SET NULL"), nullable=True)
    receipt_date    = Column(Date, nullable=False)
    qty_received    = Column(Numeric(14, 3), nullable=False)
    qty_remaining   = Column(Numeric(14, 3), nullable=False)   # decremented as stock is issued
    unit_cost       = Column(Numeric(18, 6), nullable=False)
    total_value     = Column(Numeric(18, 4), nullable=False)   # qty_remaining × unit_cost (kept in sync)
    is_exhausted    = Column(Boolean, default=False, nullable=False, index=True)

    product   = relationship("Product")
    material  = relationship("Material")
    lot       = relationship("Lot")
    warehouse = relationship("Warehouse")


from sqlalchemy import event as _event  # noqa: E402
_event.listen(Stock, "before_insert", _sync_available)
_event.listen(Stock, "before_update", _sync_available)
