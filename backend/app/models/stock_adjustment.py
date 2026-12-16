"""M60 D2/D3/D4: pending stock adjustments. A count difference, in-warehouse transfer, scrap or sample draw (raw materials and
products; from the ecosystem command API and from the handheld terminals) is NOT booked when it is entered: it waits here for the
responsible manager (level 1) and, above the company's thresholds, the plant manager (level 2). Booking happens on the last
approval; a rejection leaves the stock unchanged. Tenant table."""
import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class StockAdjustment(Base):
    __tablename__ = "stock_adjustments"
    __table_args__ = (Index("ix_stock_adjustments_status", "status", "requested_at"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    number = Column(String(30), nullable=False, index=True)
    kind = Column(String(16), nullable=False)               # COUNT | TRANSFER | SCRAP | SAMPLE_DRAW
    reason_code = Column(String(16), nullable=False)        # kind, or LAB_SAMPLE | LAB_TRIAL | STABILITY (kind SAMPLE_DRAW)
    stock_type = Column(String(10), nullable=False)         # PRODUCT | MATERIAL
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="RESTRICT"), nullable=True)
    warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False)
    location_id = Column(UUID(as_uuid=True), ForeignKey("storage_locations.id", ondelete="SET NULL"), nullable=True)
    to_location_id = Column(UUID(as_uuid=True), ForeignKey("storage_locations.id", ondelete="SET NULL"), nullable=True)
    lot_id = Column(UUID(as_uuid=True), ForeignKey("lots.id", ondelete="RESTRICT"), nullable=True)
    uom = Column(String(10), nullable=False)
    book_quantity = Column(Numeric(14, 3), nullable=False)  # on hand when the difference was entered
    counted_quantity = Column(Numeric(14, 3), nullable=True)
    quantity = Column(Numeric(14, 3), nullable=False)       # |difference| / moved quantity (> 0)
    delta = Column(Numeric(14, 3), nullable=False)          # signed effect on the source stock row
    value_kes = Column(Numeric(16, 2), nullable=False, default=0)   # |delta| x standard cost (0 without a cost)
    level_required = Column(Integer, nullable=False, default=1)
    status = Column(String(12), nullable=False, default="PENDING_1")   # PENDING_1 | PENDING_2 | APPROVED | REJECTED | FAILED
    reason = Column(Text, nullable=False)
    reference = Column(String(64), nullable=True)           # trial / study id, free reference
    source = Column(String(12), nullable=False)             # command | handheld
    command_id = Column(UUID(as_uuid=True), nullable=True)
    requested_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    requested_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    l1_role = Column(String(60), nullable=False)
    l2_role = Column(String(60), nullable=True)
    l1_by = Column(UUID(as_uuid=True), nullable=True)
    l1_at = Column(DateTime(timezone=True), nullable=True)
    l1_note = Column(Text, nullable=True)
    l2_by = Column(UUID(as_uuid=True), nullable=True)
    l2_at = Column(DateTime(timezone=True), nullable=True)
    l2_note = Column(Text, nullable=True)
    rejected_reason = Column(Text, nullable=True)
    movement_id = Column(UUID(as_uuid=True), nullable=True)
    error = Column(Text, nullable=True)                     # why booking failed at approval (stock changed since)
