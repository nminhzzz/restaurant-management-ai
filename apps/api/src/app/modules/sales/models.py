"""Sales module tables."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    DECIMAL,
    JSON,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base import (  # PaymentTransaction defaults match enums.PaymentStatus values
    Base,
    BigInteger,
    DateTime3,
    clock_now,
)


class DemOrder(Base):
    __tablename__ = "DEM_ORDER"
    business_date: Mapped[date] = mapped_column("BusinessDate", Date, primary_key=True)
    count: Mapped[int] = mapped_column("SoDaCap", Integer, nullable=False, default=1)


class InvoiceCounter(Base):
    __tablename__ = "DEM_HOA_DON"
    business_date: Mapped[date] = mapped_column("BusinessDate", Date, primary_key=True)
    count: Mapped[int] = mapped_column("SoDaCap", Integer, nullable=False, default=0)


class Order(Base):
    __tablename__ = "ORDER"
    id: Mapped[int] = mapped_column("MaOrder", BigInteger, primary_key=True, autoincrement=True)
    display_code: Mapped[str | None] = mapped_column(
        "MaOrderHienThi", String(30), nullable=True, unique=True
    )
    request_id: Mapped[str | None] = mapped_column(
        "MaYeuCauGui", String(36), nullable=True, unique=True
    )
    business_date: Mapped[date] = mapped_column("BusinessDate", Date, nullable=False)
    table_id: Mapped[int | None] = mapped_column(
        "MaBan",
        ForeignKey("BAN.MaBan", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    order_type: Mapped[str] = mapped_column(
        "LoaiDon", String(20), nullable=False, default="T\u1ea1i ch\u1ed7"
    )
    status: Mapped[str] = mapped_column(
        "TrangThai", String(30), nullable=False, default="\u0110ang m\u1edf"
    )
    cancel_reason: Mapped[str | None] = mapped_column("LyDoHuy", String(500), nullable=True)
    created_by: Mapped[int | None] = mapped_column(
        "NguoiTao",
        ForeignKey("NGUOI_DUNG.MaNguoiDung", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        "NgayTao", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime | None] = mapped_column("NgayCapNhat", DateTime3, nullable=True)
    total: Mapped[Decimal] = mapped_column(
        "TongTien", DECIMAL(18, 2), nullable=False, default=Decimal("0")
    )
    closed_at: Mapped[datetime | None] = mapped_column("ThoiDiemDong", DateTime3, nullable=True)
    __table_args__ = (
        CheckConstraint(
            "(LoaiDon = 'T\u1ea1i ch\u1ed7' AND MaBan IS NOT NULL) "
            "OR (LoaiDon = 'Mang v\u1ec1' AND MaBan IS NULL)",
            name="dine_in_needs_a_table",
        ),
        Index("ix_ORDER_BusinessDate_MaBan", "BusinessDate", "MaBan"),
        Index("ix_ORDER_BusinessDate_TrangThai", "BusinessDate", "TrangThai"),
    )


class OrderLine(Base):
    __tablename__ = "CHI_TIET_ORDER"
    id: Mapped[int] = mapped_column(
        "MaChiTietOrder", BigInteger, primary_key=True, autoincrement=True
    )
    order_id: Mapped[int] = mapped_column(
        "MaOrder",
        ForeignKey("ORDER.MaOrder", ondelete="CASCADE", onupdate="RESTRICT"),
        nullable=False,
    )
    dish_id: Mapped[int] = mapped_column(
        "MaMon",
        ForeignKey("MON_AN.MaMon", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=False,
    )
    price_version_id: Mapped[int | None] = mapped_column(
        "MaPhienBanGia",
        ForeignKey("LICH_SU_GIA_MON.MaPhienBanGia", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    recipe_id: Mapped[int | None] = mapped_column(
        "MaCongThuc",
        ForeignKey("CONG_THUC.MaCongThuc", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    note: Mapped[str | None] = mapped_column("GhiChu", String(500), nullable=True)
    quantity: Mapped[int] = mapped_column("SoLuong", Integer, default=1)
    unit_price: Mapped[Decimal] = mapped_column(
        "DonGia", DECIMAL(18, 2), nullable=False, default=Decimal("0")
    )
    total: Mapped[Decimal | None] = mapped_column("ThanhTien", DECIMAL(18, 2), nullable=True)
    added_at: Mapped[datetime] = mapped_column(
        "ThoiDiemThem", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )
    status: Mapped[str] = mapped_column("TrangThai", String(20), nullable=False, default="Ch\u1edd")
    request_line_id: Mapped[str | None] = mapped_column(
        "MaYeuCauDong", String(36), nullable=True, unique=True
    )
    __table_args__ = (
        CheckConstraint("SoLuong > 0", name="quantity_positive"),
        Index("ix_CHI_TIET_ORDER_MaMon_MaOrder", "MaMon", "MaOrder"),
        Index("ix_CHI_TIET_ORDER_MaOrder_TrangThai", "MaOrder", "TrangThai"),
    )


class TableMoveLog(Base):
    __tablename__ = "LICH_SU_DOI_BAN"
    id: Mapped[int] = mapped_column(
        "MaLichSuDoiBan", BigInteger, primary_key=True, autoincrement=True
    )
    order_id: Mapped[int] = mapped_column(
        "MaOrder",
        ForeignKey("ORDER.MaOrder", ondelete="CASCADE", onupdate="RESTRICT"),
        nullable=False,
    )
    from_table: Mapped[int | None] = mapped_column(
        "MaBanNguon",
        ForeignKey("BAN.MaBan", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    to_table: Mapped[int | None] = mapped_column(
        "MaBanDich",
        ForeignKey("BAN.MaBan", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        "ThoiDiem", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )
    performed_by: Mapped[int | None] = mapped_column(
        "NguoiThucHien",
        BigInteger,
        ForeignKey("NGUOI_DUNG.MaNguoiDung", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )


class PaymentTransaction(Base):
    __tablename__ = "GIAO_DICH_THANH_TOAN"
    id: Mapped[int] = mapped_column(
        "MaGiaoDichTT", BigInteger, primary_key=True, autoincrement=True
    )
    order_id: Mapped[int] = mapped_column(
        "MaOrder",
        ForeignKey("ORDER.MaOrder", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=False,
    )
    amount: Mapped[Decimal] = mapped_column("SoTien", DECIMAL(18, 2), nullable=False)
    method: Mapped[str] = mapped_column(
        "PhuongThuc", String(20), nullable=False, default="Ti\u1ec1n m\u1eb7t"
    )
    status: Mapped[str] = mapped_column(
        "TrangThai", String(40), nullable=False, default="Ch\u1edd thanh to\u00e1n"
    )
    business_date: Mapped[date] = mapped_column("BusinessDate", Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        "NgayTao", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )
    qr_code: Mapped[str | None] = mapped_column("MaQR", String(500), nullable=True)
    qr_created_at: Mapped[datetime | None] = mapped_column(
        "ThoiDiemTaoQR", DateTime3, nullable=True
    )
    deadline: Mapped[datetime | None] = mapped_column("ThoiDiemHetHan", DateTime3, nullable=True)
    gateway_transaction_id: Mapped[str | None] = mapped_column(
        "MaGiaoDichCong", String(100), nullable=True, unique=True
    )
    webhook_content: Mapped[str | None] = mapped_column(
        "NoiDungWebhook", String(2000), nullable=True
    )
    bank_ref: Mapped[str | None] = mapped_column("MaGiaoDichNganHang", String(100), nullable=True)
    evidence: Mapped[str | None] = mapped_column(
        "AnhChungTu", Text().with_variant(mysql.LONGTEXT(), "mysql"), nullable=True
    )
    __table_args__ = (
        Index("ix_GIAO_DICH_THANH_TOAN_MaOrder_TrangThai", "MaOrder", "TrangThai"),
        Index("ix_GIAO_DICH_THANH_TOAN_BusinessDate_TrangThai", "BusinessDate", "TrangThai"),
        # Two deliveries of the same bank transfer must never both settle.
        Index("uq_GIAO_DICH_THANH_TOAN_MaGiaoDichNganHang", "MaGiaoDichNganHang", unique=True),
    )


class PaymentException(Base):
    """Money that could not be applied automatically (FR-SALE-16/17).

    One row per gateway transfer (`MaGiaoDichCong`), so a repeated webhook never
    creates a second exception. A manager applies it to the order or records that
    the refund happened outside the system.
    """

    __tablename__ = "NGOAI_LE_THANH_TOAN"
    id: Mapped[int] = mapped_column("MaNgoaiLe", BigInteger, primary_key=True, autoincrement=True)
    payment_transaction_id: Mapped[int | None] = mapped_column(
        "MaGiaoDichTT",
        ForeignKey("GIAO_DICH_THANH_TOAN.MaGiaoDichTT", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    order_id: Mapped[int | None] = mapped_column(
        "MaOrder",
        ForeignKey("ORDER.MaOrder", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    bank_ref: Mapped[str] = mapped_column(
        "MaGiaoDichCong", String(100), nullable=False, unique=True
    )
    amount: Mapped[Decimal] = mapped_column("SoTien", DECIMAL(18, 2), nullable=False)
    status: Mapped[str] = mapped_column(
        "TrangThai", String(30), nullable=False, default="Chờ xử lý"
    )
    reason: Mapped[str | None] = mapped_column("LyDo", String(255), nullable=True)
    note: Mapped[str | None] = mapped_column("GhiChu", String(255), nullable=True)
    business_date: Mapped[date] = mapped_column("BusinessDate", Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        "NgayTao", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column("ThoiDiemXuLy", DateTime3, nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(
        "NguoiXuLy",
        ForeignKey("NGUOI_DUNG.MaNguoiDung", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    # FR-SALE-17(c): a refund recorded outside the system needs its bank reference
    # and the amount actually returned, not just a free-text note.
    refund_ref: Mapped[str | None] = mapped_column("MaThamChieuHoan", String(100), nullable=True)
    refund_amount: Mapped[Decimal | None] = mapped_column(
        "SoTienHoan", DECIMAL(18, 2), nullable=True
    )
    __table_args__ = (
        Index("ix_NGOAI_LE_THANH_TOAN_TrangThai", "TrangThai"),
        Index("ix_NGOAI_LE_THANH_TOAN_BusinessDate", "BusinessDate"),
    )


class Invoice(Base):
    __tablename__ = "HOA_DON"
    id: Mapped[int] = mapped_column("MaHoaDon", BigInteger, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(
        "MaOrder",
        ForeignKey("ORDER.MaOrder", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=False,
        unique=True,
    )
    business_date: Mapped[date] = mapped_column("BusinessDate", Date, nullable=False)
    issued_at: Mapped[datetime] = mapped_column(
        "ThoiDiemXuat", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )
    total: Mapped[Decimal] = mapped_column(
        "TongTien", DECIMAL(18, 2), nullable=False, default=Decimal("0")
    )
    print_count: Mapped[int] = mapped_column("SoLanIn", Integer, nullable=False, default=1)
    payment_transaction_id: Mapped[int | None] = mapped_column(
        "MaGiaoDichThanhToan",
        BigInteger,
        ForeignKey("GIAO_DICH_THANH_TOAN.MaGiaoDichTT", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    invoice_number: Mapped[str | None] = mapped_column("SoHoaDon", String(50), nullable=True)
    # FR-SALE-26: a reprint must show what was issued, not today's names/prices.
    snapshot: Mapped[dict[str, Any] | None] = mapped_column("NoiDungChup", JSON, nullable=True)
    payment_method: Mapped[str | None] = mapped_column(
        "PhuongThucThanhToan", String(20), nullable=True
    )
    issued_by: Mapped[int | None] = mapped_column(
        "NguoiLap",
        BigInteger,
        ForeignKey("NGUOI_DUNG.MaNguoiDung", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    __table_args__ = (
        Index("ix_HOA_DON_ThoiDiemXuat", "ThoiDiemXuat"),
        Index("ix_HOA_DON_BusinessDate", "BusinessDate"),
        # Report Bảng 30: SoHoaDon must not repeat.
        Index("uq_HOA_DON_SoHoaDon", "SoHoaDon", unique=True),
    )


class ElectronicInvoice(Base):
    """One root e-invoice request per paid invoice (handoff 2026-11-28).

    `HOA_DON` keeps the frozen sale; this row tracks its issue at the provider. The fixed
    `MaThamChieu` lets a lost reply be looked up instead of issuing a second invoice.
    """

    __tablename__ = "HOA_DON_DIEN_TU"
    id: Mapped[int] = mapped_column(
        "MaHoaDonDienTu", BigInteger, primary_key=True, autoincrement=True
    )
    invoice_id: Mapped[int] = mapped_column(
        "MaHoaDon",
        BigInteger,
        ForeignKey("HOA_DON.MaHoaDon", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=False,
        unique=True,
    )
    reference: Mapped[str] = mapped_column("MaThamChieu", String(64), nullable=False, unique=True)
    provider: Mapped[str] = mapped_column("NhaCungCap", String(30), nullable=False)
    environment: Mapped[str] = mapped_column("MoiTruong", String(20), nullable=False)
    status: Mapped[str] = mapped_column("TrangThai", String(30), nullable=False)
    # What was sent: frozen lines, tax split, seller and buyer. Never written to logs.
    request: Mapped[dict[str, Any]] = mapped_column("DuLieuGui", JSON, nullable=False)
    provider_transaction_id: Mapped[str | None] = mapped_column("MaGiaoDichNCC", String(100))
    template: Mapped[str | None] = mapped_column("MauSo", String(20))
    series: Mapped[str | None] = mapped_column("KyHieu", String(20))
    number: Mapped[str | None] = mapped_column("SoHoaDonDienTu", String(20))
    issued_at: Mapped[datetime | None] = mapped_column("ThoiDiemPhatHanh", DateTime3)
    lookup_code: Mapped[str | None] = mapped_column("MaTraCuu", String(100))
    error: Mapped[str | None] = mapped_column("LoiPhatHanh", String(500))
    # The provider's PDF, kept so a reprint shows exactly what was issued.
    pdf: Mapped[bytes | None] = mapped_column(
        "NoiDungPdf", LargeBinary().with_variant(mysql.MEDIUMBLOB(), "mysql")
    )
    attempts: Mapped[int] = mapped_column("SoLanGui", Integer, nullable=False, default=0)
    # Mailing the stored PDF to the buyer (handoff 2026-11-29). Tracked apart from
    # `TrangThai`: a mail failure never changes an issued invoice.
    email_to: Mapped[str | None] = mapped_column("EmailNhan", String(100))
    email_status: Mapped[str | None] = mapped_column("TrangThaiEmail", String(20))
    email_attempts: Mapped[int] = mapped_column(
        "SoLanGuiEmail", Integer, nullable=False, default=0, server_default="0"
    )
    email_error: Mapped[str | None] = mapped_column("LoiGuiEmail", String(500))
    email_sent_at: Mapped[datetime | None] = mapped_column("ThoiDiemGuiEmail", DateTime3)
    issued_by: Mapped[int | None] = mapped_column(
        "NguoiPhatHanh",
        BigInteger,
        ForeignKey("NGUOI_DUNG.MaNguoiDung", ondelete="RESTRICT", onupdate="RESTRICT"),
    )
    created_at: Mapped[datetime] = mapped_column(
        "ThoiDiemTao", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        "ThoiDiemCapNhat", DateTime3, default=clock_now, onupdate=clock_now, nullable=False
    )
    __table_args__ = (Index("ix_HOA_DON_DIEN_TU_TrangThai", "TrangThai"),)


class KitchenTicket(Base):
    __tablename__ = "PHIEU_BEP"
    id: Mapped[int] = mapped_column("MaPhieuBep", BigInteger, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(
        "MaOrder",
        ForeignKey("ORDER.MaOrder", ondelete="CASCADE", onupdate="RESTRICT"),
        nullable=False,
    )
    content: Mapped[str | None] = mapped_column("NoiDung", String(2000), nullable=True)
    print_status: Mapped[str] = mapped_column(
        "TrangThaiIn", String(20), nullable=False, default="Ch\u1edd in"
    )
    status: Mapped[str] = mapped_column(
        "TrangThai", String(20), nullable=False, default="Ch\u1edd in"
    )
    print_count: Mapped[int] = mapped_column("SoLanIn", Integer, nullable=False, default=0)
    print_cycle_attempts: Mapped[int] = mapped_column(
        "SoLanThuTrongDot", Integer, nullable=False, default=0
    )
    print_next_attempt_at: Mapped[datetime | None] = mapped_column("LanThuTiepTheo", DateTime3)
    print_lease_token: Mapped[str | None] = mapped_column("MaKhoaIn", String(36))
    print_lease_until: Mapped[datetime | None] = mapped_column("HanKhoaIn", DateTime3)
    print_error: Mapped[str | None] = mapped_column("LoiIn", String(500))
    printed_at: Mapped[datetime | None] = mapped_column("ThoiDiemIn", DateTime3)
    created_at: Mapped[datetime] = mapped_column(
        "NgayTao", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )
    __table_args__ = (Index("ix_PHIEU_BEP_HangDoi", "TrangThaiIn", "LanThuTiepTheo"),)


class Reservation(Base):
    """A server-side line held for a selection before an ORDER exists (FR-SALE-01)."""

    __tablename__ = "GIU_CHO_MON"
    id: Mapped[int] = mapped_column("MaGiuCho", BigInteger, primary_key=True, autoincrement=True)
    selection_code: Mapped[str] = mapped_column("MaLuotChon", String(36), nullable=False)
    user_id: Mapped[int] = mapped_column(
        "MaNguoiDung",
        BigInteger,
        ForeignKey("NGUOI_DUNG.MaNguoiDung", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=False,
    )
    table_id: Mapped[int | None] = mapped_column(
        "MaBan",
        BigInteger,
        ForeignKey("BAN.MaBan", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    order_id: Mapped[int | None] = mapped_column(
        "MaOrder",
        BigInteger,
        ForeignKey("ORDER.MaOrder", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    dish_id: Mapped[int] = mapped_column(
        "MaMon",
        BigInteger,
        ForeignKey("MON_AN.MaMon", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=False,
    )
    recipe_id: Mapped[int | None] = mapped_column(
        "MaCongThuc",
        BigInteger,
        ForeignKey("CONG_THUC.MaCongThuc", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    price_version_id: Mapped[int | None] = mapped_column(
        "MaPhienBanGia",
        BigInteger,
        ForeignKey("LICH_SU_GIA_MON.MaPhienBanGia", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    quantity: Mapped[int] = mapped_column("SoLuong", Integer, nullable=False)
    note: Mapped[str | None] = mapped_column("GhiChu", String(500), nullable=True)
    expires_at: Mapped[datetime] = mapped_column("ThoiDiemHetHan", DateTime3, nullable=False)
    status: Mapped[str] = mapped_column("TrangThai", String(20), nullable=False, default="Đang giữ")
    request_id: Mapped[str | None] = mapped_column("MaYeuCauGui", String(36), nullable=True)
    request_line_id: Mapped[str | None] = mapped_column("MaDongYeuCau", String(36), nullable=True)
    order_line_id: Mapped[int | None] = mapped_column(
        "MaChiTietOrder",
        BigInteger,
        ForeignKey("CHI_TIET_ORDER.MaChiTietOrder", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
        unique=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        "NgayTao", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )
    __table_args__ = (
        UniqueConstraint("MaYeuCauGui", "MaDongYeuCau", name="uq_GIU_CHO_MON_request_line"),
        Index("ix_GIU_CHO_MON_MaLuotChon_TrangThai", "MaLuotChon", "TrangThai"),
        Index("ix_GIU_CHO_MON_TrangThai_ThoiDiemHetHan", "TrangThai", "ThoiDiemHetHan"),
        CheckConstraint("SoLuong > 0", name="positive_quantity"),
    )


class ReservationDetail(Base):
    __tablename__ = "CHI_TIET_GIU_CHO"
    reservation_id: Mapped[int] = mapped_column(
        "MaGiuCho",
        BigInteger,
        ForeignKey("GIU_CHO_MON.MaGiuCho", ondelete="CASCADE", onupdate="RESTRICT"),
        primary_key=True,
    )
    lot_id: Mapped[int] = mapped_column(
        "MaLoNguyenLieu",
        BigInteger,
        ForeignKey("LO_NGUYEN_LIEU.MaLoNguyenLieu", ondelete="RESTRICT", onupdate="RESTRICT"),
        primary_key=True,
    )
    quantity: Mapped[Decimal] = mapped_column("SoLuongGiu", DECIMAL(18, 6), nullable=False)
    __table_args__ = (
        CheckConstraint("SoLuongGiu > 0", name="positive_quantity"),
        Index("ix_CHI_TIET_GIU_CHO_MaLoNguyenLieu_MaGiuCho", "MaLoNguyenLieu", "MaGiuCho"),
    )
