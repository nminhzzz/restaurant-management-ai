"""Stored portion count per dish for the order screen (handoff 2026-11-28).

The table is derived data: the API fills it on start-up and keeps it current, so this
revision creates it empty and needs no backfill.

Revision ID: d28112600001
Revises: d23112600001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "d28112600001"
down_revision: str | Sequence[str] | None = "d23112600001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "SO_SUAT_KHA_DUNG",
        sa.Column("MaMon", sa.BigInteger(), nullable=False),
        sa.Column("SoSuat", sa.Integer(), nullable=True),
        sa.Column("PhienBan", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "ThoiDiemTinh",
            mysql.DATETIME(fsp=3),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(3)"),
        ),
        sa.ForeignKeyConstraint(
            ["MaMon"], ["MON_AN.MaMon"], ondelete="CASCADE", onupdate="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("MaMon"),
    )


def downgrade() -> None:
    op.drop_table("SO_SUAT_KHA_DUNG")
