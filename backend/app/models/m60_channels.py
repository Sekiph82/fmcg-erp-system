"""M60.G4 data-sync channels: a saved, company-owned connection to an outside file/sheet source (Google Sheets, SFTP drop).

The non-secret settings live in `config`; the credential (service-account key, SSH key or password) is stored encrypted in
`secret` and never returned by the API. A sync is bound to a channel through its options (channel_id, path, format)."""
import uuid

from sqlalchemy import JSON, Boolean, Column, DateTime, String, Text, func
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class SyncChannel(Base):
    __tablename__ = "ds_channels"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(100), nullable=False)
    kind = Column(String(10), nullable=False)                # SHEETS | SFTP
    config = Column(JSON, nullable=False, default=dict)
    secret = Column(Text, nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    last_test_at = Column(DateTime(timezone=True), nullable=True)
    last_test_ok = Column(Boolean, nullable=True)
    last_test_detail = Column(Text, nullable=True)
    created_by = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
