import uuid
import enum
from datetime import date
from sqlalchemy import (
    Column, String, Text, Numeric, Integer, Boolean,
    ForeignKey, Enum, Date, DateTime, UniqueConstraint, Index, CheckConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from sqlalchemy.schema import FetchedValue

from app.db.base import Base, TimestampMixin
from app.models.finance import OperationalPostingStatus


class POPaymentStatus(str, enum.Enum):
    PENDING = "pending"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"


class ProcurementApprovalDocumentType(str, enum.Enum):
    PR = "PR"
    PO = "PO"
    RFQ = "RFQ"
    BPA = "BPA"


class PRStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    CONVERTED = "CONVERTED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class POStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    ORDERED = "ORDERED"
    PARTIALLY_RECEIVED = "PARTIALLY_RECEIVED"
    RECEIVED = "RECEIVED"
    CANCELLED = "CANCELLED"


class GRNStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    POSTED = "POSTED"


class ImportShipmentStatus(str, enum.Enum):
    PENDING = "PENDING"
    IN_TRANSIT = "IN_TRANSIT"
    ARRIVED = "ARRIVED"
    CUSTOMS_CLEARED = "CUSTOMS_CLEARED"
    DELIVERED = "DELIVERED"


class PurchaseRequisition(Base, TimestampMixin):
    __tablename__ = "purchase_requisitions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    pr_no = Column(String(50), unique=True, nullable=False, index=True)
    requester_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    cost_center_id = Column(UUID(as_uuid=True), ForeignKey("cost_centers.id", ondelete="SET NULL"), nullable=True, index=True)
    department = Column(String(100), nullable=True)
    required_date = Column(Date, nullable=False)
    notes = Column(Text, nullable=True)
    status = Column(Enum(PRStatus), nullable=False, default=PRStatus.DRAFT)
    approved_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    rejection_reason = Column(Text, nullable=True)

    requester = relationship("User", foreign_keys=[requester_id])
    approver = relationship("User", foreign_keys=[approved_by_id])
    company = relationship("Company")
    branch = relationship("Branch")
    cost_center = relationship("CostCenter")
    lines = relationship("PRLine", back_populates="pr", cascade="all, delete-orphan",
                         order_by="PRLine.line_no")


class PRLine(Base, TimestampMixin):
    __tablename__ = "pr_lines"
    __table_args__ = (UniqueConstraint("pr_id", "line_no", name="uq_pr_line"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    pr_id = Column(UUID(as_uuid=True), ForeignKey("purchase_requisitions.id", ondelete="CASCADE"), nullable=False)
    line_no = Column(Integer, nullable=False)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="RESTRICT"), nullable=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    description = Column(String(255), nullable=True)
    quantity = Column(Numeric(14, 3), nullable=False)
    unit = Column(String(20), nullable=False, default="KG")
    estimated_unit_cost = Column(Numeric(14, 4), nullable=True)
    preferred_supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)
    notes = Column(Text, nullable=True)

    pr = relationship("PurchaseRequisition", back_populates="lines")
    material = relationship("Material")
    product = relationship("Product")
    preferred_supplier = relationship("Supplier")


class PurchaseOrder(Base, TimestampMixin):
    __tablename__ = "purchase_orders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    po_no = Column(String(50), unique=True, nullable=False, index=True)
    supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False)
    pr_id = Column(UUID(as_uuid=True), ForeignKey("purchase_requisitions.id", ondelete="SET NULL"), nullable=True)
    bpa_id = Column(UUID(as_uuid=True), ForeignKey("blanket_purchase_agreements.id", ondelete="RESTRICT"), nullable=True, index=True)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    cost_center_id = Column(UUID(as_uuid=True), ForeignKey("cost_centers.id", ondelete="SET NULL"), nullable=True, index=True)
    department = Column(String(100), nullable=True, index=True)
    order_date = Column(Date, nullable=False)
    expected_delivery_date = Column(Date, nullable=False)
    payment_terms = Column(String(100), nullable=True)
    currency = Column(String(10), nullable=False, default="USD")
    exchange_rate = Column(Numeric(10, 6), nullable=False, default=1.0)
    # M57.S01.T015: the exchange_rates record (and its date) the rate came from; set by a database trigger for every writer
    exchange_rate_id = Column(UUID(as_uuid=True), ForeignKey("exchange_rates.id", ondelete="SET NULL"), nullable=True,
                              server_default=FetchedValue())
    exchange_rate_date = Column(Date, nullable=True, server_default=FetchedValue())
    status = Column(Enum(POStatus), nullable=False, default=POStatus.DRAFT)
    notes = Column(Text, nullable=True)
    approved_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # Payment tracking (optional — only populated when payments are made)
    payment_status = Column(Enum(POPaymentStatus), nullable=False, default=POPaymentStatus.PENDING)
    payment_method = Column(String(20), nullable=True)   # overrides supplier preferred; freeform to stay flexible
    mpesa_reference = Column(String(100), nullable=True)  # last successful M-Pesa reference

    supplier = relationship("Supplier")
    pr = relationship("PurchaseRequisition")
    blanket_agreement = relationship("BlanketPurchaseAgreement", back_populates="release_orders")
    company = relationship("Company")
    branch = relationship("Branch")
    cost_center = relationship("CostCenter")
    approver = relationship("User", foreign_keys=[approved_by_id])
    created_by = relationship("User", foreign_keys=[created_by_id])
    lines = relationship("POLine", back_populates="po", cascade="all, delete-orphan",
                         order_by="POLine.line_no")
    goods_receipts = relationship("GoodsReceipt", back_populates="po")
    import_shipment = relationship("ImportShipment", back_populates="po", uselist=False)
    supplier_payments = relationship(
        "SupplierPayment", back_populates="po",
        order_by="SupplierPayment.created_at",
        cascade="all, delete-orphan",
    )


class POLine(Base, TimestampMixin):
    __tablename__ = "po_lines"
    __table_args__ = (UniqueConstraint("po_id", "line_no", name="uq_po_line"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    po_id = Column(UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False)
    pr_line_id = Column(UUID(as_uuid=True), ForeignKey("pr_lines.id", ondelete="SET NULL"), nullable=True)
    line_no = Column(Integer, nullable=False)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="RESTRICT"), nullable=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    description = Column(String(255), nullable=True)
    ordered_quantity = Column(Numeric(14, 3), nullable=False)
    unit = Column(String(20), nullable=False, default="KG")
    unit_price = Column(Numeric(14, 4), nullable=False, default=0)
    tax_rate = Column(Numeric(6, 4), nullable=False, default=0)
    received_quantity = Column(Numeric(14, 3), nullable=False, default=0)

    po = relationship("PurchaseOrder", back_populates="lines")
    pr_line = relationship("PRLine")
    material = relationship("Material")
    product = relationship("Product")


class GoodsReceipt(Base, TimestampMixin):
    __tablename__ = "goods_receipts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    grn_no = Column(String(50), unique=True, nullable=False, index=True)
    po_id = Column(UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    cost_center_id = Column(UUID(as_uuid=True), ForeignKey("cost_centers.id", ondelete="SET NULL"), nullable=True, index=True)
    department = Column(String(100), nullable=True, index=True)
    received_date = Column(Date, nullable=False)
    received_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False)
    notes = Column(Text, nullable=True)
    status = Column(Enum(GRNStatus), nullable=False, default=GRNStatus.DRAFT)

    po = relationship("PurchaseOrder", back_populates="goods_receipts")
    company = relationship("Company")
    branch = relationship("Branch")
    cost_center = relationship("CostCenter")
    received_by = relationship("User")
    warehouse = relationship("Warehouse")
    lines = relationship("GRNLine", back_populates="grn", cascade="all, delete-orphan")


class GRNLine(Base, TimestampMixin):
    __tablename__ = "grn_lines"
    __table_args__ = (
        CheckConstraint(
            "accepted_volume_m3 IS NULL OR accepted_volume_m3 > 0",
            name="ck_grn_lines_accepted_volume_positive",
        ),
        Index("ix_grn_lines_posting_batch_id", "posting_batch_id"),
        Index("ix_grn_lines_journal_entry_id", "journal_entry_id"),
        Index("ix_grn_lines_accounting_status", "accounting_status"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    grn_id = Column(UUID(as_uuid=True), ForeignKey("goods_receipts.id", ondelete="CASCADE"), nullable=False)
    po_line_id = Column(UUID(as_uuid=True), ForeignKey("po_lines.id", ondelete="SET NULL"), nullable=True)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="RESTRICT"), nullable=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    received_quantity = Column(Numeric(14, 3), nullable=False)
    accepted_quantity = Column(Numeric(14, 3), nullable=False)
    accepted_volume_m3 = Column(Numeric(14, 6), nullable=True)
    rejected_quantity = Column(Numeric(14, 3), nullable=False, default=0)
    unit = Column(String(20), nullable=False, default="KG")
    lot_number = Column(String(100), nullable=True)
    expiry_date = Column(Date, nullable=True)
    notes = Column(Text, nullable=True)
    stock_movement_id = Column(UUID(as_uuid=True), ForeignKey("stock_movements.id", ondelete="SET NULL"), nullable=True)
    posting_batch_id = Column(UUID(as_uuid=True), ForeignKey("accounting_posting_batches.id", ondelete="SET NULL"),
                              nullable=True)
    journal_entry_id = Column(UUID(as_uuid=True), ForeignKey("journal_entries.id", ondelete="SET NULL"), nullable=True)
    accounting_status = Column(Enum(OperationalPostingStatus, name="operational_posting_status"), nullable=True)
    posting_error = Column(Text, nullable=True)

    grn = relationship("GoodsReceipt", back_populates="lines")
    po_line = relationship("POLine")
    material = relationship("Material")
    product = relationship("Product")
    posting_batch = relationship("AccountingPostingBatch", foreign_keys=[posting_batch_id])
    journal_entry = relationship("JournalEntry", foreign_keys=[journal_entry_id])


class ImportShipment(Base, TimestampMixin):
    __tablename__ = "import_shipments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    shipment_no = Column(String(50), unique=True, nullable=False, index=True)
    po_id = Column(UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    cost_center_id = Column(UUID(as_uuid=True), ForeignKey("cost_centers.id", ondelete="SET NULL"), nullable=True, index=True)
    department = Column(String(100), nullable=True, index=True)
    bl_number = Column(String(100), nullable=True)
    vessel_name = Column(String(255), nullable=True)
    port_of_loading = Column(String(100), nullable=True)
    port_of_discharge = Column(String(100), nullable=True)
    eta = Column(Date, nullable=True)
    ata = Column(Date, nullable=True)
    customs_ref = Column(String(100), nullable=True)
    customs_cleared_at = Column(DateTime(timezone=True), nullable=True)
    landed_cost_freight = Column(Numeric(14, 2), nullable=True)
    landed_cost_insurance = Column(Numeric(14, 2), nullable=True)
    landed_cost_duties = Column(Numeric(14, 2), nullable=True)
    landed_cost_other = Column(Numeric(14, 2), nullable=True)
    status = Column(Enum(ImportShipmentStatus), nullable=False, default=ImportShipmentStatus.PENDING)
    notes = Column(Text, nullable=True)

    po = relationship("PurchaseOrder", back_populates="import_shipment")
    company = relationship("Company")
    branch = relationship("Branch")
    cost_center = relationship("CostCenter")


class SupplierPayment(Base, TimestampMixin):
    """
    Records a payment made to a supplier against a PO.
    Supports bank, cash and M-Pesa. Partial payments are allowed.
    Intended as the source of truth for future finance module reconciliation.
    """
    __tablename__ = "supplier_payments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    po_id = Column(UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    cost_center_id = Column(UUID(as_uuid=True), ForeignKey("cost_centers.id", ondelete="SET NULL"), nullable=True, index=True)
    department = Column(String(100), nullable=True, index=True)
    payment_date = Column(Date, nullable=False)
    amount = Column(Numeric(16, 4), nullable=False)
    method = Column(String(20), nullable=False, default="bank")   # bank | cash | mpesa
    reference = Column(String(100), nullable=True)                # M-Pesa receipt / bank ref
    notes = Column(Text, nullable=True)
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    po = relationship("PurchaseOrder", back_populates="supplier_payments")
    supplier = relationship("Supplier")
    company = relationship("Company")
    branch = relationship("Branch")
    cost_center = relationship("CostCenter")
    created_by = relationship("User")


class RFQStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    SENT = "SENT"
    RESPONSES_RECEIVED = "RESPONSES_RECEIVED"
    AWARDED = "AWARDED"
    CANCELLED = "CANCELLED"


class RFQResponseStatus(str, enum.Enum):
    PENDING = "PENDING"
    SUBMITTED = "SUBMITTED"
    AWARDED = "AWARDED"
    REJECTED = "REJECTED"


class RFQAwardStatus(str, enum.Enum):
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class RFQAwardApprovalStatus(str, enum.Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    SKIPPED = "SKIPPED"


class RFQInvitationStatus(str, enum.Enum):
    PENDING = "PENDING"
    ISSUED = "ISSUED"


class RFQEvaluationDimension(str, enum.Enum):
    TECHNICAL = "TECHNICAL"
    COMMERCIAL = "COMMERCIAL"


class RFQEvaluationStatus(str, enum.Enum):
    NOT_EVALUATED = "NOT_EVALUATED"
    QUALIFIED = "QUALIFIED"
    DISQUALIFIED = "DISQUALIFIED"


class BPAStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class RFQRequest(Base, TimestampMixin):
    __tablename__ = "rfq_requests"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rfq_no = Column(String(50), unique=True, nullable=False, index=True)
    pr_id = Column(UUID(as_uuid=True), ForeignKey("purchase_requisitions.id", ondelete="SET NULL"), nullable=True)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    cost_center_id = Column(UUID(as_uuid=True), ForeignKey("cost_centers.id", ondelete="SET NULL"), nullable=True, index=True)
    department = Column(String(100), nullable=True, index=True)
    title = Column(String(300), nullable=False)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="SET NULL"), nullable=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    description = Column(String(500), nullable=True)
    # ``quantity`` remains populated for legacy single-line RFQs. New sourcing
    # events may instead carry one or more RFQLine rows.
    quantity = Column(Numeric(14, 3), nullable=True)
    unit = Column(String(20), nullable=False, default="KG")
    required_by = Column(Date, nullable=True)
    response_deadline = Column(Date, nullable=True)
    status = Column(Enum(RFQStatus), nullable=False, default=RFQStatus.DRAFT)
    awarded_supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)
    notes = Column(String(1000), nullable=True)
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    pr = relationship("PurchaseRequisition")
    company = relationship("Company")
    branch = relationship("Branch")
    cost_center = relationship("CostCenter")
    awarded_supplier = relationship("Supplier", foreign_keys=[awarded_supplier_id])
    responses = relationship("RFQResponse", back_populates="rfq", cascade="all, delete-orphan")
    lines = relationship(
        "RFQLine",
        back_populates="rfq",
        cascade="all, delete-orphan",
        order_by="RFQLine.line_no",
    )
    evaluation_criteria = relationship(
        "RFQEvaluationCriterion",
        back_populates="rfq",
        cascade="all, delete-orphan",
        order_by="RFQEvaluationCriterion.code",
    )
    awards = relationship("RFQAward", back_populates="rfq", order_by="RFQAward.revision_no", passive_deletes="all")


class RFQLine(Base, TimestampMixin):
    """A sourcing-event requirement, attached to the existing RFQ aggregate."""

    __tablename__ = "rfq_request_lines"
    __table_args__ = (
        UniqueConstraint("rfq_id", "line_no", name="uq_rfq_request_line"),
        CheckConstraint("line_no > 0", name="ck_rfq_request_line_number_positive"),
        CheckConstraint(
            "quantity > 0 AND quantity NOT IN ('NaN', 'Infinity', '-Infinity')",
            name="ck_rfq_request_line_quantity_positive",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rfq_id = Column(UUID(as_uuid=True), ForeignKey("rfq_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    line_no = Column(Integer, nullable=False)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="SET NULL"), nullable=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    description = Column(String(500), nullable=True)
    quantity = Column(Numeric(14, 3), nullable=False)
    unit = Column(String(20), nullable=False, default="KG")
    required_by = Column(Date, nullable=True)
    notes = Column(String(1000), nullable=True)

    rfq = relationship("RFQRequest", back_populates="lines")
    material = relationship("Material")
    product = relationship("Product")


class RFQResponse(Base, TimestampMixin):
    __tablename__ = "rfq_responses"
    __table_args__ = (
        UniqueConstraint("rfq_id", "supplier_id", name="uq_rfq_response_supplier"),
        CheckConstraint(
            "quoted_unit_price IS NULL OR (quoted_unit_price > 0 AND quoted_unit_price NOT IN ('NaN', 'Infinity', '-Infinity'))",
            name="ck_rfq_response_quoted_price_positive",
        ),
        CheckConstraint("lead_time_days IS NULL OR lead_time_days >= 0", name="ck_rfq_response_lead_time_nonnegative"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rfq_id = Column(UUID(as_uuid=True), ForeignKey("rfq_requests.id", ondelete="CASCADE"), nullable=False)
    supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False)
    quoted_unit_price = Column(Numeric(14, 4), nullable=True)
    quoted_currency = Column(String(10), nullable=False, default="KES")
    lead_time_days = Column(Integer, nullable=True)
    valid_until = Column(Date, nullable=True)
    payment_terms = Column(String(100), nullable=True)
    notes = Column(String(1000), nullable=True)
    status = Column(Enum(RFQResponseStatus), nullable=False, default=RFQResponseStatus.PENDING)
    score = Column(Numeric(5, 2), nullable=True)
    invitation_status = Column(
        Enum(RFQInvitationStatus), nullable=False, default=RFQInvitationStatus.PENDING
    )
    invitation_issued_at = Column(DateTime(timezone=True), nullable=True)
    invitation_issued_by_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL", name="fk_rfq_responses_invitation_issued_by_id_users"),
        nullable=True,
    )
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    submitted_by_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL", name="fk_rfq_responses_submitted_by_id_users"),
        nullable=True,
    )
    evaluation_status = Column(
        Enum(RFQEvaluationStatus), nullable=False, default=RFQEvaluationStatus.NOT_EVALUATED
    )

    rfq = relationship("RFQRequest", back_populates="responses")
    supplier = relationship("Supplier")
    invitation_issued_by = relationship("User", foreign_keys=[invitation_issued_by_id])
    submitted_by = relationship("User", foreign_keys=[submitted_by_id])
    evaluations = relationship(
        "RFQResponseEvaluation",
        back_populates="response",
        cascade="all, delete-orphan",
        order_by="RFQResponseEvaluation.criterion_id, RFQResponseEvaluation.revision_no",
    )
    line_quotes = relationship(
        "RFQResponseLineQuote",
        back_populates="response",
        order_by="RFQResponseLineQuote.rfq_line_id",
        passive_deletes="all",
    )


class RFQResponseLineQuote(Base, TimestampMixin):
    """Supplier's itemized unit quote for one multi-line RFQ requirement."""

    __tablename__ = "rfq_response_line_quotes"
    __table_args__ = (
        UniqueConstraint("response_id", "rfq_line_id", name="uq_rfq_response_line_quote"),
        CheckConstraint(
            "quoted_unit_price > 0 AND quoted_unit_price NOT IN ('NaN', 'Infinity', '-Infinity')",
            name="ck_rfq_response_line_quote_price_positive",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    response_id = Column(UUID(as_uuid=True), ForeignKey("rfq_responses.id", ondelete="RESTRICT"), nullable=False, index=True)
    rfq_line_id = Column(UUID(as_uuid=True), ForeignKey("rfq_request_lines.id", ondelete="RESTRICT"), nullable=False)
    quoted_unit_price = Column(Numeric(14, 4), nullable=False)
    quoted_currency = Column(String(10), nullable=False)

    response = relationship("RFQResponse", back_populates="line_quotes")
    rfq_line = relationship("RFQLine")


class RFQEvaluationCriterion(Base, TimestampMixin):
    """Buyer-configured weighted criterion for comparing bids in one RFQ."""

    __tablename__ = "rfq_evaluation_criteria"
    __table_args__ = (
        UniqueConstraint("rfq_id", "code", name="uq_rfq_evaluation_criterion_code"),
        CheckConstraint(
            "weight_percent > 0 AND weight_percent <= 100 AND weight_percent NOT IN ('NaN', 'Infinity', '-Infinity')",
            name="ck_rfq_evaluation_criterion_weight_range",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rfq_id = Column(
        UUID(as_uuid=True), ForeignKey("rfq_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code = Column(String(50), nullable=False)
    name = Column(String(200), nullable=False)
    dimension = Column(Enum(RFQEvaluationDimension), nullable=False)
    weight_percent = Column(Numeric(5, 2), nullable=False)
    is_mandatory = Column(Boolean, nullable=False, default=False)
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    rfq = relationship("RFQRequest", back_populates="evaluation_criteria")
    created_by = relationship("User")
    evaluations = relationship("RFQResponseEvaluation", back_populates="criterion", cascade="all, delete-orphan")


class RFQResponseEvaluation(Base, TimestampMixin):
    """Actor-attributed score for one supplier response and RFQ criterion."""

    __tablename__ = "rfq_response_evaluations"
    __table_args__ = (
        UniqueConstraint(
            "response_id", "criterion_id", "revision_no", name="uq_rfq_response_evaluation_revision"
        ),
        CheckConstraint("revision_no >= 1", name="ck_rfq_response_evaluation_revision_positive"),
        CheckConstraint(
            "score >= 0 AND score <= 100 AND score NOT IN ('NaN', 'Infinity', '-Infinity')",
            name="ck_rfq_response_evaluation_score_range",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    response_id = Column(
        UUID(as_uuid=True), ForeignKey("rfq_responses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    criterion_id = Column(
        UUID(as_uuid=True),
        ForeignKey("rfq_evaluation_criteria.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    revision_no = Column(Integer, nullable=False, default=1)
    score = Column(Numeric(5, 2), nullable=False)
    passes_gate = Column(Boolean, nullable=True)
    comments = Column(String(1000), nullable=True)
    evaluator_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    evaluated_at = Column(DateTime(timezone=True), nullable=False)

    response = relationship("RFQResponse", back_populates="evaluations")
    criterion = relationship("RFQEvaluationCriterion", back_populates="evaluations")
    evaluator = relationship("User")


class RFQAward(Base, TimestampMixin):
    """Immutable RFQ award proposal and its final approval state."""

    __tablename__ = "rfq_awards"
    __table_args__ = (
        UniqueConstraint("rfq_id", "revision_no", name="uq_rfq_award_revision"),
        CheckConstraint("revision_no >= 1", name="ck_rfq_award_revision_positive"),
        CheckConstraint("total_amount >= 0 AND total_amount NOT IN ('NaN', 'Infinity', '-Infinity')", name="ck_rfq_award_total_amount_nonnegative"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rfq_id = Column(UUID(as_uuid=True), ForeignKey("rfq_requests.id", ondelete="RESTRICT"), nullable=False, index=True)
    revision_no = Column(Integer, nullable=False)
    status = Column(Enum(RFQAwardStatus, name="rfqawardstatus"), nullable=False, default=RFQAwardStatus.PENDING_APPROVAL)
    total_amount = Column(Numeric(30, 7), nullable=False)
    currency = Column(String(10), nullable=False)
    justification = Column(String(1000), nullable=False)
    requested_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    requested_at = Column(DateTime(timezone=True), nullable=False)
    decided_at = Column(DateTime(timezone=True), nullable=True)

    rfq = relationship("RFQRequest", back_populates="awards")
    requested_by = relationship("User", foreign_keys=[requested_by_id])
    allocations = relationship("RFQAwardAllocation", back_populates="award", cascade="all, delete-orphan", order_by="RFQAwardAllocation.id")
    approvals = relationship("RFQAwardApproval", back_populates="award", cascade="all, delete-orphan", order_by="RFQAwardApproval.approval_level, RFQAwardApproval.id")


class RFQAwardAllocation(Base, TimestampMixin):
    """One supplier's quantity share of one RFQ item award proposal."""

    __tablename__ = "rfq_award_allocations"
    __table_args__ = (
        UniqueConstraint("award_id", "response_id", "rfq_line_id", name="uq_rfq_award_allocation_line_response"),
        CheckConstraint("quantity > 0 AND quantity NOT IN ('NaN', 'Infinity', '-Infinity')", name="ck_rfq_award_allocation_quantity_positive"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    award_id = Column(UUID(as_uuid=True), ForeignKey("rfq_awards.id", ondelete="CASCADE"), nullable=False, index=True)
    response_id = Column(UUID(as_uuid=True), ForeignKey("rfq_responses.id", ondelete="RESTRICT"), nullable=False)
    rfq_line_id = Column(UUID(as_uuid=True), ForeignKey("rfq_request_lines.id", ondelete="RESTRICT"), nullable=True)
    quantity = Column(Numeric(14, 3), nullable=False)

    award = relationship("RFQAward", back_populates="allocations")
    response = relationship("RFQResponse")
    rfq_line = relationship("RFQLine")


class RFQAwardApproval(Base, TimestampMixin):
    """Snapshot vote assignment for one configured procurement approval rule."""

    __tablename__ = "rfq_award_approvals"
    __table_args__ = (
        UniqueConstraint("award_id", "approval_rule_id", "approver_user_id", name="uq_rfq_award_approval_assignee"),
        CheckConstraint("approval_level >= 1", name="ck_rfq_award_approval_level_positive"),
        CheckConstraint(
            "(decision_status = 'PENDING' AND decided_by_id IS NULL AND decided_at IS NULL) OR "
            "(decision_status <> 'PENDING' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL)",
            name="ck_rfq_award_approval_decision_attribution",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    award_id = Column(UUID(as_uuid=True), ForeignKey("rfq_awards.id", ondelete="CASCADE"), nullable=False, index=True)
    approval_rule_id = Column(UUID(as_uuid=True), ForeignKey("procurement_approval_rules.id", ondelete="RESTRICT"), nullable=False)
    approval_level = Column(Integer, nullable=False)
    rule_name = Column(String(255), nullable=False)
    requires_all_matching_approvers = Column(Boolean, nullable=False, default=False)
    approver_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    decision_status = Column(Enum(RFQAwardApprovalStatus, name="rfqawardapprovalstatus"), nullable=False, default=RFQAwardApprovalStatus.PENDING)
    decided_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    comments = Column(String(1000), nullable=True)

    award = relationship("RFQAward", back_populates="approvals")
    approval_rule = relationship("ProcurementApprovalRule")
    approver = relationship("User", foreign_keys=[approver_user_id])
    decided_by = relationship("User", foreign_keys=[decided_by_id])


class BlanketPurchaseAgreement(Base, TimestampMixin):
    __tablename__ = "blanket_purchase_agreements"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    bpa_no = Column(String(50), unique=True, nullable=False, index=True)
    supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    cost_center_id = Column(UUID(as_uuid=True), ForeignKey("cost_centers.id", ondelete="SET NULL"), nullable=True, index=True)
    department = Column(String(100), nullable=True, index=True)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="SET NULL"), nullable=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    description = Column(String(300), nullable=True)
    agreed_unit_price = Column(Numeric(14, 4), nullable=False)
    currency = Column(String(10), nullable=False, default="KES")
    agreed_quantity = Column(Numeric(14, 3), nullable=True)
    consumed_quantity = Column(Numeric(14, 3), nullable=False, default=0)
    unit = Column(String(20), nullable=False, default="KG")
    valid_from = Column(Date, nullable=False)
    valid_to = Column(Date, nullable=False)
    payment_terms = Column(String(100), nullable=True)
    status = Column(Enum(BPAStatus), nullable=False, default=BPAStatus.ACTIVE)
    notes = Column(String(1000), nullable=True)
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    supplier = relationship("Supplier")
    company = relationship("Company")
    branch = relationship("Branch")
    cost_center = relationship("CostCenter")
    price_breaks = relationship(
        "BlanketAgreementPriceBreak",
        back_populates="agreement",
        cascade="all, delete-orphan",
        order_by="BlanketAgreementPriceBreak.min_quantity",
    )
    release_orders = relationship("PurchaseOrder", back_populates="blanket_agreement")


class BlanketAgreementPriceBreak(Base, TimestampMixin):
    """All-units BPA price selected by release quantity and effective date."""

    __tablename__ = "blanket_agreement_price_breaks"
    __table_args__ = (
        CheckConstraint("min_quantity > 0 AND min_quantity < 'Infinity'::numeric", name="ck_bpa_price_break_min_quantity_positive"),
        CheckConstraint("unit_price > 0 AND unit_price < 'Infinity'::numeric", name="ck_bpa_price_break_unit_price_positive"),
        CheckConstraint("effective_to >= effective_from", name="ck_bpa_price_break_validity_order"),
        Index("ix_bpa_price_break_agreement_effective", "agreement_id", "effective_from", "effective_to"),
        Index("ix_bpa_price_break_agreement_min", "agreement_id", "min_quantity"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agreement_id = Column(
        UUID(as_uuid=True),
        ForeignKey("blanket_purchase_agreements.id", ondelete="CASCADE"),
        nullable=False,
    )
    min_quantity = Column(Numeric(14, 3), nullable=False)
    unit_price = Column(Numeric(14, 4), nullable=False)
    effective_from = Column(Date, nullable=False)
    effective_to = Column(Date, nullable=False)
    notes = Column(String(500), nullable=True)

    agreement = relationship("BlanketPurchaseAgreement", back_populates="price_breaks")


class AutoReorderPolicy(Base, TimestampMixin):
    __tablename__ = "auto_reorder_policies"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="SET NULL"), nullable=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    warehouse_id = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="SET NULL"), nullable=True)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    cost_center_id = Column(UUID(as_uuid=True), ForeignKey("cost_centers.id", ondelete="SET NULL"), nullable=True, index=True)
    department = Column(String(100), nullable=True, index=True)
    reorder_point = Column(Numeric(14, 3), nullable=False)
    reorder_quantity = Column(Numeric(14, 3), nullable=False)
    max_stock_level = Column(Numeric(14, 3), nullable=True)
    lead_time_days = Column(Integer, nullable=False, default=7)
    preferred_supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)
    auto_create_pr = Column(Boolean, nullable=False, default=True)
    active_flag = Column(Boolean, nullable=False, default=True)
    notes = Column(String(500), nullable=True)

    preferred_supplier = relationship("Supplier")
    company = relationship("Company")
    branch = relationship("Branch")
    cost_center = relationship("CostCenter")


class SupplierEvaluation(Base, TimestampMixin):
    __tablename__ = "supplier_evaluations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="CASCADE"), nullable=False)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    cost_center_id = Column(UUID(as_uuid=True), ForeignKey("cost_centers.id", ondelete="SET NULL"), nullable=True, index=True)
    department = Column(String(100), nullable=True, index=True)
    evaluation_date = Column(Date, nullable=False)
    po_id = Column(UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="SET NULL"), nullable=True)
    on_time_delivery_score = Column(Numeric(5, 2), nullable=False)
    quality_score = Column(Numeric(5, 2), nullable=False)
    price_competitiveness_score = Column(Numeric(5, 2), nullable=False)
    responsiveness_score = Column(Numeric(5, 2), nullable=False)
    overall_score = Column(Numeric(5, 2), nullable=False)
    evaluator_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    notes = Column(Text, nullable=True)

    supplier = relationship("Supplier")
    company = relationship("Company")
    branch = relationship("Branch")
    cost_center = relationship("CostCenter")
    evaluator = relationship("User")
    po = relationship("PurchaseOrder")


class ProcurementApprovalRule(Base, TimestampMixin):
    __tablename__ = "procurement_approval_rules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rule_name = Column(String(255), nullable=False)
    document_type = Column(Enum(ProcurementApprovalDocumentType), nullable=False, index=True)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    cost_center_id = Column(UUID(as_uuid=True), ForeignKey("cost_centers.id", ondelete="SET NULL"), nullable=True, index=True)
    department = Column(String(100), nullable=True, index=True)
    supplier_category = Column(String(100), nullable=True, index=True)
    product_category = Column(String(100), nullable=True, index=True)
    min_amount = Column(Numeric(16, 4), nullable=True)
    max_amount = Column(Numeric(16, 4), nullable=True)
    currency = Column(String(10), nullable=True)
    approval_level = Column(Integer, nullable=False, default=1)
    approver_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approver_role_id = Column(UUID(as_uuid=True), ForeignKey("roles.id", ondelete="SET NULL"), nullable=True)
    requires_all_matching_approvers = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)
    effective_from = Column(Date, nullable=True)
    effective_to = Column(Date, nullable=True)
    notes = Column(Text, nullable=True)

    company = relationship("Company")
    branch = relationship("Branch")
    cost_center = relationship("CostCenter")
    approver_user = relationship("User", foreign_keys=[approver_user_id])
    approver_role = relationship("Role", foreign_keys=[approver_role_id])
