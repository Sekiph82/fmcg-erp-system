import uuid
from sqlalchemy import Column, String, Boolean, Integer, Table, ForeignKey, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.base import Base, TimestampMixin

# Association table: user <-> role
user_role = Table(
    "user_role",
    Base.metadata,
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("role_id", UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    # M52.S01.T017: roles are assigned per company; NULL = all companies (superusers / backfill only). Not part of the mapped key.
    # The ORM never writes a NULL: an assignment made through the relationship belongs to the ACTIVE company (SQL default expression).
    Column("company_id", UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=True,
           default=text("app_default_company_id()")),
)


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), unique=True, nullable=False, index=True)
    username = Column(String(100), unique=True, nullable=False, index=True)
    full_name = Column(String(255), nullable=False)
    hashed_password = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    is_superuser = Column(Boolean, default=False, nullable=False)
    must_change_password = Column(Boolean, default=False, nullable=False)
    auth_session_version = Column(Integer, default=0, server_default=text("0"), nullable=False)

    roles = relationship("Role", secondary=user_role, back_populates="users")
    access_scopes = relationship("AccessScope", back_populates="user", cascade="all, delete-orphan")
    two_fa_settings = relationship("User2FASettings", back_populates="user", uselist=False)

