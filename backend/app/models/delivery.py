import uuid
import enum
from sqlalchemy import (
    Column, String, Text, Numeric, Integer, Boolean,
    ForeignKey, Enum, Date, DateTime, Index, text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.base import Base, TimestampMixin


class TripStatus(str, enum.Enum):
    PLANNED = "PLANNED"
    LOADING = "LOADING"
    IN_TRANSIT = "IN_TRANSIT"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class TripOrderStatus(str, enum.Enum):
    PENDING = "PENDING"
    DELIVERED = "DELIVERED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    RESCHEDULED = "RESCHEDULED"


class DeliveryTrip(Base, TimestampMixin):
    """A vehicle trip to deliver multiple orders on a given day."""

    __tablename__ = "delivery_trips"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    trip_no = Column(String(50), unique=True, nullable=False, index=True)
    trip_date = Column(Date, nullable=False)
    vehicle_plate = Column(String(50), nullable=True)
    vehicle_type = Column(String(50), nullable=True)    # e.g. "MOTORBIKE", "3-TON TRUCK"
    driver_name = Column(String(255), nullable=True)
    driver_phone = Column(String(50), nullable=True)
    warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=True)
    rep_id = Column(UUID(as_uuid=True), ForeignKey("sales_reps.id", ondelete="SET NULL"), nullable=True)
    driver_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)  # driver's own login (field app)
    status = Column(Enum(TripStatus, name="delivery_tripstatus"), nullable=False, default=TripStatus.PLANNED)
    capacity_kg = Column(Numeric(10, 2), nullable=True)  # max load
    route_notes = Column(Text, nullable=True)
    departed_at = Column(DateTime(timezone=True), nullable=True)
    returned_at = Column(DateTime(timezone=True), nullable=True)
    last_lat = Column(Numeric(10, 7), nullable=True)      # live position from the driver's phone while on the road
    last_lng = Column(Numeric(10, 7), nullable=True)
    last_seen_at = Column(DateTime(timezone=True), nullable=True)
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    warehouse = relationship("Warehouse")
    created_by = relationship("User", foreign_keys=[created_by_id])
    orders = relationship("TripOrder", back_populates="trip",
                          cascade="all, delete-orphan",
                          order_by="TripOrder.delivery_sequence")


class TripOrder(Base, TimestampMixin):
    """Links a shipment to a delivery trip with sequence and status."""

    __tablename__ = "trip_orders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    trip_id = Column(UUID(as_uuid=True), ForeignKey("delivery_trips.id", ondelete="CASCADE"), nullable=False)
    shipment_id = Column(UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=False)
    delivery_sequence = Column(Integer, nullable=False, default=1)
    status = Column(Enum(TripOrderStatus), nullable=False, default=TripOrderStatus.PENDING)
    failure_reason = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)

    trip = relationship("DeliveryTrip", back_populates="orders")
    shipment = relationship("Shipment")
    pod = relationship("ProofOfDelivery", back_populates="trip_order", uselist=False)


class ProofOfDelivery(Base, TimestampMixin):
    """Delivery confirmation captured at point of delivery."""

    __tablename__ = "proof_of_deliveries"
    __table_args__ = (  # one proof of delivery per trip stop, even under double taps / retries
        Index("uq_pod_trip_order", "trip_order_id", unique=True, postgresql_where=text("trip_order_id IS NOT NULL")),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    shipment_id = Column(UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=False)
    trip_order_id = Column(UUID(as_uuid=True), ForeignKey("trip_orders.id", ondelete="SET NULL"), nullable=True)
    received_by = Column(String(255), nullable=True)       # name of person at delivery point
    signature_text = Column(String(255), nullable=True)    # typed confirmation / PIN
    photo_url = Column(Text, nullable=True)                # URL to uploaded photo
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    gps_lat = Column(Numeric(10, 7), nullable=True)
    gps_lng = Column(Numeric(10, 7), nullable=True)
    notes = Column(Text, nullable=True)
    signature_key = Column(String(64), nullable=True)   # signature image in document storage
    confirmed_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    shipment = relationship("Shipment")
    trip_order = relationship("TripOrder", back_populates="pod")
    confirmed_by = relationship("User")


class ShipmentCrate(Base, TimestampMixin):
    """M56.S02.T003 one returnable crate of a shipment (one order per crate set), labelled `{shipment_no}-{seq:02d}`.
    PACKED at packing, LOADED when scanned onto the trip's vehicle, DELIVERED at the POD."""

    __tablename__ = "shipment_crates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    shipment_id = Column(UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False, index=True)
    seq = Column(Integer, nullable=False)
    code = Column(String(80), nullable=False)
    status = Column(String(10), nullable=False, default="PACKED")   # PACKED | LOADED | DELIVERED
    trip_id = Column(UUID(as_uuid=True), ForeignKey("delivery_trips.id", ondelete="SET NULL"), nullable=True, index=True)
    loaded_at = Column(DateTime(timezone=True), nullable=True)
    loaded_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class CrateMovement(Base, TimestampMixin):
    """M56.S02.T003 returnable crates: OUT = left full with the shop at delivery, RETURN = empties collected.
    The shop's balance is OUT - RETURN; a trip's empties on the van are its RETURN rows."""

    __tablename__ = "crate_movements"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    customer_id = Column(UUID(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True)
    shipment_id = Column(UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="SET NULL"), nullable=True)
    trip_id = Column(UUID(as_uuid=True), ForeignKey("delivery_trips.id", ondelete="SET NULL"), nullable=True, index=True)
    kind = Column(String(10), nullable=False)   # OUT | RETURN
    qty = Column(Integer, nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
