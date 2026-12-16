"""M60 (INT-122 / C3): approved product claims (versioned from FormuLab releases) and the flags raised when a claim is withdrawn."""
import uuid

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint

from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base, TimestampMixin


class ProductClaim(Base, TimestampMixin):
    """Approved claim of a product; same for every market. A claim that a later release no longer lists is `withdrawn`."""
    __tablename__ = "product_claims"
    __table_args__ = (UniqueConstraint("product_id", "claim_key", name="uq_product_claims_product_key"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    claim_key = Column(String(300), nullable=False)      # lower-cased, whitespace-collapsed claim text
    claim_text = Column(String(300), nullable=False)
    status_detail = Column(String(30), nullable=False, default="supported")   # supported | supported_with_conditions
    conditions = Column(JSON, nullable=True)
    status = Column(String(12), nullable=False, default="approved")           # approved | withdrawn
    first_release_id = Column(UUID(as_uuid=True), nullable=True)
    last_release_id = Column(UUID(as_uuid=True), nullable=True)
    version = Column(Integer, nullable=False, default=1)
    withdrawn_at = Column(DateTime(timezone=True), nullable=True)


class ClaimUseFlag(Base, TimestampMixin):
    """An active use of a withdrawn claim, or a label-text update request, for the brand manager to resolve."""
    __tablename__ = "claim_use_flags"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    claim_key = Column(String(300), nullable=False)
    kind = Column(String(30), nullable=False)       # withdrawn_use | label_text_update
    surface = Column(String(40), nullable=False)    # shop | connect | ads | social | blog | email | web | label | sales_sheet | catalogue
    reference_type = Column(String(60), nullable=True)
    reference_id = Column(String(100), nullable=True)
    detail = Column(Text, nullable=True)
    status = Column(String(10), nullable=False, default="open")   # open | resolved
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    resolved_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
