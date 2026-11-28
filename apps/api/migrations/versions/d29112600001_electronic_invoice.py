"""Electronic invoice requests (handoff 2026-11-28, phát hành hóa đơn điện tử).

Adds a table only; HOA_DON and its frozen snapshot stay as they are so older invoices
remain readable for reconciliation.

Revision ID: d29112600001
Revises: d23112600001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "d29112600001"
down_revision: str | Sequence[str] | None = "d23112600001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "HOA_DON_DIEN_TU",
        sa.Column("MaHoaDonDienTu", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("MaHoaDon", sa.BigInteger(), nullable=False),
        sa.Column("MaThamChieu", sa.String(64), nullable=False),
        sa.Column("NhaCungCap", sa.String(30), nullable=False),
        sa.Column("MoiTruong", sa.String(20), nullable=False),
        sa.Column("TrangThai", sa.String(30), nullable=False),
        sa.Column("DuLieuGui", sa.JSON(), nullable=False),
        sa.Column("MaGiaoDichNCC", sa.String(100), nullable=True),
        sa.Column("MauSo", sa.String(20), nullable=True),
        sa.Column("KyHieu", sa.String(20), nullable=True),
        sa.Column("SoHoaDonDienTu", sa.String(20), nullable=True),
        sa.Column("ThoiDiemPhatHanh", mysql.DATETIME(fsp=3), nullable=True),
        sa.Column("MaTraCuu", sa.String(100), nullable=True),
        sa.Column("LoiPhatHanh", sa.String(500), nullable=True),
        sa.Column("NoiDungPdf", mysql.MEDIUMBLOB(), nullable=True),
        sa.Column("SoLanGui", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("NguoiPhatHanh", sa.BigInteger(), nullable=True),
        sa.Column(
            "ThoiDiemTao",
            mysql.DATETIME(fsp=3),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(3)"),
        ),
        sa.Column(
            "ThoiDiemCapNhat",
            mysql.DATETIME(fsp=3),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(3)"),
        ),
        sa.PrimaryKeyConstraint("MaHoaDonDienTu"),
        sa.ForeignKeyConstraint(
            ["MaHoaDon"], ["HOA_DON.MaHoaDon"], ondelete="RESTRICT", onupdate="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["NguoiPhatHanh"],
            ["NGUOI_DUNG.MaNguoiDung"],
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        # One root request per paid invoice and one reference per request: two clicks or
        # two tills cannot create a second invoice at the provider.
        sa.UniqueConstraint("MaHoaDon", name="uq_HOA_DON_DIEN_TU_MaHoaDon"),
        sa.UniqueConstraint("MaThamChieu", name="uq_HOA_DON_DIEN_TU_MaThamChieu"),
    )
    op.create_index("ix_HOA_DON_DIEN_TU_TrangThai", "HOA_DON_DIEN_TU", ["TrangThai"])


def downgrade() -> None:
    op.drop_index("ix_HOA_DON_DIEN_TU_TrangThai", table_name="HOA_DON_DIEN_TU")
    op.drop_table("HOA_DON_DIEN_TU")
