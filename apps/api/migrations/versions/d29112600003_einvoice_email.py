"""Track mailing the issued e-invoice PDF to the buyer (handoff 2026-11-29).

Adds nullable columns to HOA_DON_DIEN_TU only; rows issued before this keep no mail state.

Revision ID: d29112600003
Revises: d29112600002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "d29112600003"
down_revision: str | Sequence[str] | None = "d29112600002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("HOA_DON_DIEN_TU", sa.Column("EmailNhan", sa.String(100), nullable=True))
    op.add_column("HOA_DON_DIEN_TU", sa.Column("TrangThaiEmail", sa.String(20), nullable=True))
    op.add_column(
        "HOA_DON_DIEN_TU",
        sa.Column("SoLanGuiEmail", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column("HOA_DON_DIEN_TU", sa.Column("LoiGuiEmail", sa.String(500), nullable=True))
    op.add_column(
        "HOA_DON_DIEN_TU", sa.Column("ThoiDiemGuiEmail", mysql.DATETIME(fsp=3), nullable=True)
    )


def downgrade() -> None:
    for column in (
        "ThoiDiemGuiEmail",
        "LoiGuiEmail",
        "SoLanGuiEmail",
        "TrangThaiEmail",
        "EmailNhan",
    ):
        op.drop_column("HOA_DON_DIEN_TU", column)
