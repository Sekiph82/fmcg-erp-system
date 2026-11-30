"""M57.S03.T007 content-addressed engineering artifacts (see services/ecosystem_artifacts.py)."""
import uuid

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class EcosystemArtifact(Base):
    """M57.S03.T007: an engineering/lab file exchanged by reference (contract `artifact`). Content-addressed: the bytes live under
    their SHA-256, the row is PENDING until an upload with exactly the announced size and digest passes the type check."""
    __tablename__ = "ecosystem_artifacts"
    __table_args__ = (UniqueConstraint("content_sha256", name="uq_ecosystem_artifacts_content_sha256"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    content_sha256 = Column(String(64), nullable=False)
    byte_size = Column(Integer, nullable=False)
    media_type = Column(String(60), nullable=False)
    file_name = Column(String(255), nullable=False)
    kind = Column(String(30), nullable=True)
    status = Column(String(10), nullable=False, default="PENDING")     # PENDING | READY
    upload_expires_at = Column(DateTime(timezone=True), nullable=True)
    uploaded_at = Column(DateTime(timezone=True), nullable=True)
    service_account_id = Column(UUID(as_uuid=True), ForeignKey("service_accounts.id", ondelete="RESTRICT"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
