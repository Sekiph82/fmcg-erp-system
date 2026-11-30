"""M57.S03.T005/T006 import records of specialist releases (FormuLab formula releases, PackLab packaging spec releases).

The record keeps the release id (idempotency), the recomputed content digest, the source versions and the named approver (IdP
subject linked to an ERP user); the ERP object it created stays DRAFT until an independent ERP approval. Tenant tables (company_id
comes from the importing service account's company).
"""
import uuid

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class FormulaReleaseImport(Base):
    __tablename__ = "formula_release_imports"
    __table_args__ = (UniqueConstraint("release_id", name="uq_formula_release_imports_release_id"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    release_id = Column(UUID(as_uuid=True), nullable=False)
    recipe_id = Column(UUID(as_uuid=True), ForeignKey("recipes.id", ondelete="RESTRICT"), nullable=False, index=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    formula_id = Column(String(100), nullable=False)
    formula_code = Column(String(100), nullable=False)
    version_id = Column(String(100), nullable=False)
    version_number = Column(Integer, nullable=False)
    version_content_sha256 = Column(String(64), nullable=True)
    content_sha256 = Column(String(64), nullable=False)
    approver_subject = Column(String(255), nullable=False)
    approver_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    approved_at = Column(DateTime(timezone=True), nullable=False)
    released_at = Column(DateTime(timezone=True), nullable=False)
    service_account_id = Column(UUID(as_uuid=True), ForeignKey("service_accounts.id", ondelete="RESTRICT"), nullable=False)
    shelf_life_days = Column(Integer, nullable=True)
    approved_claims = Column(JSON, nullable=True)
    imported_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

