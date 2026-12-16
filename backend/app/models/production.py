import uuid
import enum
from datetime import datetime
from sqlalchemy import (
    Column, String, Text, Numeric, Boolean, Integer,
    ForeignKey, Enum, DateTime, UniqueConstraint, Index, CheckConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from sqlalchemy.schema import FetchedValue

from app.db.base import Base, TimestampMixin
from app.models.finance import OperationalPostingStatus


class ProductionPlanStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    CONFIRMED = "CONFIRMED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class ProductionOrderStatus(str, enum.Enum):
    PLANNED = "PLANNED"
    RELEASED = "RELEASED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class DowntimeReason(str, enum.Enum):
    BREAKDOWN = "BREAKDOWN"
    MAINTENANCE = "MAINTENANCE"
    CHANGEOVER = "CHANGEOVER"
    MATERIAL_SHORTAGE = "MATERIAL_SHORTAGE"
    QUALITY_HOLD = "QUALITY_HOLD"
    OTHER = "OTHER"


class ProductionPlan(Base, TimestampMixin):
    __tablename__ = "production_plans"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_no = Column(String(50), unique=True, nullable=False, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(Enum(ProductionPlanStatus), nullable=False, default=ProductionPlanStatus.DRAFT)
    planned_date = Column(DateTime(timezone=True), nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    creator = relationship("User", foreign_keys=[created_by])
    lines = relationship(
        "ProductionPlanLine",
        back_populates="plan",
        cascade="all, delete-orphan",
        order_by="ProductionPlanLine.line_no",
    )


class ProductionPlanLine(Base, TimestampMixin):
    __tablename__ = "production_plan_lines"
    __table_args__ = (
        UniqueConstraint("plan_id", "line_no", name="uq_plan_line_no"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_id = Column(UUID(as_uuid=True), ForeignKey("production_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    line_no = Column(Integer, nullable=False)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    recipe_id = Column(UUID(as_uuid=True), ForeignKey("recipes.id", ondelete="RESTRICT"), nullable=False)
    target_quantity = Column(Numeric(14, 3), nullable=False)
    uom = Column(String(20), nullable=False, default="KG")
    target_warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False)
    planned_date = Column(DateTime(timezone=True), nullable=True)
    notes = Column(Text, nullable=True)

    plan = relationship("ProductionPlan", back_populates="lines")
    product = relationship("Product")
    recipe = relationship("Recipe")
    target_warehouse = relationship("Warehouse")
    production_orders = relationship("ProductionOrder", back_populates="plan_line")


class ProductionOrder(Base, TimestampMixin):
    __tablename__ = "production_orders"
    __table_args__ = (
        CheckConstraint(
            "backordered_quantity >= 0 AND backordered_quantity <= planned_quantity",
            name="ck_production_orders_backordered_quantity_range",
        ),
        CheckConstraint(
            "actual_quantity IS NULL OR (actual_quantity > 0 AND actual_quantity <= planned_quantity)",
            name="ck_production_orders_actual_quantity_range",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_no = Column(String(50), unique=True, nullable=False, index=True)
    plan_line_id = Column(UUID(as_uuid=True), ForeignKey("production_plan_lines.id", ondelete="SET NULL"), nullable=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=False, index=True)
    recipe_id = Column(UUID(as_uuid=True), ForeignKey("recipes.id", ondelete="RESTRICT"), nullable=False)
    # M57.S01.T002: snapshot of recipes.bom_id taken by a database trigger on insert; never changes once set
    bom_id = Column(UUID(as_uuid=True), ForeignKey("advanced_boms.id", ondelete="RESTRICT"), nullable=True,
                    server_default=FetchedValue())
    planned_quantity = Column(Numeric(14, 3), nullable=False)
    actual_quantity = Column(Numeric(14, 3), nullable=True)
    backorder_of_id = Column(
        UUID(as_uuid=True),
        ForeignKey("production_orders.id", ondelete="RESTRICT", name="fk_production_orders_backorder_of"),
        nullable=True,
        index=True,
    )
    backordered_quantity = Column(Numeric(14, 3), nullable=False, default=0, server_default="0")
    batch_no = Column(String(100), nullable=True, index=True)
    uom = Column(String(20), nullable=False, default="KG")
    # M60 (C4): PILOT = small development batch of a FormuLab release made from its DRAFT recipe; its output is never sellable stock
    order_type = Column(String(10), nullable=False, default="REGULAR", server_default="REGULAR")
    status = Column(Enum(ProductionOrderStatus), nullable=False, default=ProductionOrderStatus.PLANNED)
    target_warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False)
    source_warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=True)
    scheduled_start = Column(DateTime(timezone=True), nullable=False)
    scheduled_end = Column(DateTime(timezone=True), nullable=False)
    actual_start = Column(DateTime(timezone=True), nullable=True)
    actual_end = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_by = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_production_orders_approved_by_users"),
        nullable=True,
    )
    approved_at = Column(DateTime(timezone=True), nullable=True)
    notes = Column(Text, nullable=True)

    # ── Costing (populated by production_cost_service.compute_order_cost) ─────
    total_material_cost    = Column(Numeric(18, 4), nullable=True)
    total_labor_cost       = Column(Numeric(18, 4), nullable=True)
    total_machine_cost     = Column(Numeric(18, 4), nullable=True)
    total_energy_cost      = Column(Numeric(18, 4), nullable=True)
    total_cost             = Column(Numeric(18, 4), nullable=True)
    cost_per_unit          = Column(Numeric(18, 6), nullable=True)
    standard_cost_per_unit = Column(Numeric(18, 6), nullable=True)
    cost_variance_pct      = Column(Numeric(10, 4), nullable=True)
    costing_finalized_at   = Column(DateTime(timezone=True), nullable=True)

    plan_line = relationship("ProductionPlanLine", back_populates="production_orders")
    product = relationship("Product", foreign_keys=[product_id])
    recipe = relationship("Recipe")
    target_warehouse = relationship("Warehouse", foreign_keys=[target_warehouse_id])
    source_warehouse = relationship("Warehouse", foreign_keys=[source_warehouse_id])
    creator = relationship("User", foreign_keys=[created_by])
    backorder_of = relationship(
        "ProductionOrder",
        remote_side=[id],
        foreign_keys=[backorder_of_id],
        back_populates="backorders",
    )
    backorders = relationship(
        "ProductionOrder",
        foreign_keys=[backorder_of_id],
        back_populates="backorder_of",
        passive_deletes="all",
    )
    consumptions = relationship(
        "MaterialConsumption",
        back_populates="production_order",
        cascade="all, delete-orphan",
    )
    fg_receipts = relationship(
        "FinishedGoodsReceipt",
        back_populates="production_order",
        cascade="all, delete-orphan",
    )
    downtime_logs = relationship(
        "DowntimeLog",
        back_populates="production_order",
        cascade="all, delete-orphan",
        order_by="DowntimeLog.start_time",
    )
    downtime_records = relationship(   # M57.S01.T019 canonical downtime (all five stores), read-only
        "DowntimeRecord", viewonly=True, order_by="DowntimeRecord.start_time",
        primaryjoin="ProductionOrder.id == foreign(DowntimeRecord.production_order_id)",
    )


class MaterialConsumption(Base, TimestampMixin):
    __tablename__ = "material_consumptions"
    __table_args__ = (
        Index("ix_material_consumptions_posting_batch_id", "posting_batch_id"),
        Index("ix_material_consumptions_journal_entry_id", "journal_entry_id"),
        Index("ix_material_consumptions_accounting_status", "accounting_status"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    production_order_id = Column(UUID(as_uuid=True), ForeignKey("production_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="RESTRICT"), nullable=False)
    lot_id = Column(UUID(as_uuid=True), ForeignKey("lots.id", ondelete="SET NULL"), nullable=True)
    standard_quantity = Column(Numeric(14, 4), nullable=False)
    actual_quantity = Column(Numeric(14, 4), nullable=False)
    variance_quantity = Column(Numeric(14, 4), nullable=False, default=0)
    unit = Column(String(20), nullable=False)
    source_warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False)
    stock_movement_id = Column(UUID(as_uuid=True), ForeignKey("stock_movements.id", ondelete="SET NULL"), nullable=True)
    posting_batch_id = Column(UUID(as_uuid=True), ForeignKey("accounting_posting_batches.id", ondelete="SET NULL"),
                              nullable=True)
    journal_entry_id = Column(UUID(as_uuid=True), ForeignKey("journal_entries.id", ondelete="SET NULL"), nullable=True)
    accounting_status = Column(Enum(OperationalPostingStatus, name="operational_posting_status"), nullable=True)
    posting_error = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)

    production_order = relationship("ProductionOrder", back_populates="consumptions")
    material = relationship("Material")
    lot = relationship("Lot")
    source_warehouse = relationship("Warehouse")
    stock_movement = relationship("StockMovement")
    posting_batch = relationship("AccountingPostingBatch", foreign_keys=[posting_batch_id])
    journal_entry = relationship("JournalEntry", foreign_keys=[journal_entry_id])


class FinishedGoodsReceipt(Base, TimestampMixin):
    __tablename__ = "finished_goods_receipts"
    __table_args__ = (
        Index("ix_finished_goods_receipts_posting_batch_id", "posting_batch_id"),
        Index("ix_finished_goods_receipts_journal_entry_id", "journal_entry_id"),
        Index("ix_finished_goods_receipts_accounting_status", "accounting_status"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    production_order_id = Column(UUID(as_uuid=True), ForeignKey("production_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    quantity = Column(Numeric(14, 3), nullable=False)
    uom = Column(String(20), nullable=False)
    lot_number = Column(String(100), nullable=True)
    batch_no = Column(String(100), nullable=True)
    warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False)
    stock_movement_id = Column(UUID(as_uuid=True), ForeignKey("stock_movements.id", ondelete="SET NULL"), nullable=True)
    posting_batch_id = Column(UUID(as_uuid=True), ForeignKey("accounting_posting_batches.id", ondelete="SET NULL"),
                              nullable=True)
    journal_entry_id = Column(UUID(as_uuid=True), ForeignKey("journal_entries.id", ondelete="SET NULL"), nullable=True)
    accounting_status = Column(Enum(OperationalPostingStatus, name="operational_posting_status"), nullable=True)
    posting_error = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)

    production_order = relationship("ProductionOrder", back_populates="fg_receipts")
    product = relationship("Product")
    warehouse = relationship("Warehouse")
    stock_movement = relationship("StockMovement")
    posting_batch = relationship("AccountingPostingBatch", foreign_keys=[posting_batch_id])
    journal_entry = relationship("JournalEntry", foreign_keys=[journal_entry_id])


class DowntimeLog(Base, TimestampMixin):
    __tablename__ = "downtime_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    production_order_id = Column(UUID(as_uuid=True), ForeignKey("production_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    machine_id = Column(String(100), nullable=True, index=True)
    reason = Column(Enum(DowntimeReason), nullable=False, default=DowntimeReason.OTHER)
    start_time = Column(DateTime(timezone=True), nullable=False)
    end_time = Column(DateTime(timezone=True), nullable=True)
    duration_minutes = Column(Integer, nullable=True)
    notes = Column(Text, nullable=True)

    production_order = relationship("ProductionOrder", back_populates="downtime_logs")


class DowntimeRecord(Base):
    """M57.S01.T019 (audit E2): the one canonical downtime model. Each row mirrors exactly one event of one of the five
    capture stores (downtime_logs, downtime_events, sf_downtime_logs, downtime_intelligence, breakdown_records), written by a
    database trigger of the store in the writer's transaction (migration 20261219_0110). The stores keep their workflows, ids and
    history; OEE and downtime reports read this table. Never written by the application."""
    __tablename__ = "downtime_records"
    __table_args__ = (UniqueConstraint("source", "source_id", name="uq_downtime_records_source"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source = Column(String(30), nullable=False)
    source_id = Column(UUID(as_uuid=True), nullable=False)
    production_order_id = Column(UUID(as_uuid=True), ForeignKey("production_orders.id", ondelete="SET NULL"), nullable=True, index=True)
    exec_production_order_id = Column(UUID(as_uuid=True), ForeignKey("exec_production_orders.id", ondelete="SET NULL"), nullable=True,
                                      index=True)
    work_center_id = Column(UUID(as_uuid=True), nullable=True)
    asset_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    machine_ref = Column(String(200), nullable=True, index=True)
    line_ref = Column(String(50), nullable=True)
    start_time = Column(DateTime(timezone=True), nullable=False)
    end_time = Column(DateTime(timezone=True), nullable=True)
    duration_minutes = Column(Numeric(12, 2), nullable=True)
    category = Column(String(60), nullable=True)
    reason_code = Column(String(100), nullable=True)
    reason = Column(Text, nullable=True)
    units_lost = Column(Numeric(14, 3), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)
