"""M58.S01.T002 (owner 2026-12-21): signs of a faked GPS location on gate attendance.

A browser cannot see a phone's mock-location setting, so the server looks at what it can check: a fix far from the employee's
previous fix in too short a time, a position repeated to the centimetre, a fix exactly on the site centre, an accuracy no phone
GPS reports. Such checks are kept, flagged and shown to the reader and HR (attendance_location_checks.flags ->
attendance_punches.gps_flags). A site may also name the networks a location check must come from (trusted_networks, CIDR list):
a check from elsewhere is refused.

Revision ID: 20270131_0380
Revises: 20270130_0370
"""
import sqlalchemy as sa
from alembic import op

revision = "20270131_0380"
down_revision = "20270130_0370"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("attendance_location_checks", sa.Column("flags", sa.String(200), nullable=True))
    op.add_column("attendance_punches", sa.Column("gps_flags", sa.String(200), nullable=True))
    op.add_column("attendance_sites", sa.Column("trusted_networks", sa.String(500), nullable=True))


def downgrade() -> None:
    op.drop_column("attendance_sites", "trusted_networks")
    op.drop_column("attendance_punches", "gps_flags")
    op.drop_column("attendance_location_checks", "flags")
