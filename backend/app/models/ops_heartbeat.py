"""M56.S05.T001 last success per background job (global table: the jobs run for every company; no company data in a row)."""
from sqlalchemy import Column, DateTime, String

from app.db.base import Base


class OpsJobHeartbeat(Base):
    __tablename__ = "ops_job_heartbeats"

    job = Column(String(80), primary_key=True)                  # e.g. crm.outbound_mail, hub.reconcile
    last_success_at = Column(DateTime(timezone=True), nullable=True)
    last_failure_at = Column(DateTime(timezone=True), nullable=True)
