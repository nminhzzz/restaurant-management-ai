"""Catalog module tables."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    DECIMAL,
    CheckConstraint,
    Computed,
    Date,
    ForeignKey,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base import Base, BigInteger, DateTime3, clock_now


class DishGroup(Base):
    __tablename__ = "NHOM_MON"
    id: Mapped[int] = mapped_column("MaNhomMon", BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column("TenNhomMon", String(100), nullable=False)
    display_order: Mapped[int] = mapped_column("ThuTuHienThi", Integer, nullable=False, default=0)
    is_deleted: Mapped[bool] = mapped_column("DaXoa", default=False, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column("NgayXoa", DateTime3, nullable=True)


class Ingredient(Base):
    __tablename__ = "NGUYEN_LIEU"
    id: Mapped[int] = mapped_column(
        "MaNguyenLieu", BigInteger, primary_key=True, autoincrement=True
    )
    name: Mapped[str] = mapped_column("TenNguyenLieu", String(100), nullable=False)
    unit: Mapped[str] = mapped_column("DonViTinh", String(20), nullable=False, default="kg")
    stock_qty: Mapped[Decimal] = mapped_column(
        "SoLuongTon", DECIMAL(18, 6), nullable=False, default=Decimal("0")
    )
    version: Mapped[int] = mapped_column("Version", Integer, nullable=False, default=1)
    unit_locked: Mapped[bool] = mapped_column("DaKhoaDonVi", default=False, nullable=False)
    min_stock: Mapped[Decimal | None] = mapped_column(
        "MucTonToiThieu", DECIMAL(18, 6), nullable=True
    )
    shelf_days: Mapped[int | None] = mapped_column("SoNgayBaoQuan", Integer, nullable=True)
    is_deleted: Mapped[bool] = mapped_column("DaXoa", default=False, nullable=False)
    __table_args__ = (
        CheckConstraint("SoLuongTon >= 0", name="stock_non_negative"),
        CheckConstraint(
            "MucTonToiThieu IS NULL OR MucTonToiThieu >= 0", name="min_stock_non_negative"
        ),
    )


class Supplier(Base):
    __tablename__ = "NHA_CUNG_CAP"
    id: Mapped[int] = mapped_column("MaNCC", BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column("TenNCC", String(100), nullable=False)
    phone: Mapped[str | None] = mapped_column("DienThoai", String(20), nullable=True)
    contact_name: Mapped[str | None] = mapped_column("NguoiLienHe", String(100), nullable=True)
    email: Mapped[str | None] = mapped_column("Email", String(255), nullable=True)
    address: Mapped[str | None] = mapped_column("DiaChi", String(255), nullable=True)
    is_deleted: Mapped[bool] = mapped_column("DaXoa", default=False, nullable=False)


class DiningTable(Base):
    __tablename__ = "BAN"
    id: Mapped[int] = mapped_column("MaBan", BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column("TenBan", String(50), nullable=False)
    status: Mapped[str] = mapped_column(
        "TrangThai", String(20), nullable=False, default="Tr\u1ed1ng"
    )
    current_order_id: Mapped[int | None] = mapped_column(
        "MaOrderDangPhucVu",
        BigInteger,
        ForeignKey(
            "ORDER.MaOrder",
            name="fk_BAN_MaOrderDangPhucVu_ORDER",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
            use_alter=True,
        ),
        nullable=True,
        unique=True,
    )
    area: Mapped[str | None] = mapped_column("KhuVuc", String(100), nullable=True)
    capacity: Mapped[int | None] = mapped_column("SoChoNgoi", Integer, nullable=True)
    is_deleted: Mapped[bool] = mapped_column("DaXoa", default=False, nullable=False)
    active_name: Mapped[str | None] = mapped_column(
        "TenBan_Active",
        String(50),
        Computed("CASE WHEN DaXoa = 1 THEN NULL ELSE TenBan END", persisted=True),
        unique=True,
        nullable=True,
    )


class Dish(Base):
    __tablename__ = "MON_AN"
    id: Mapped[int] = mapped_column("MaMon", BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column("TenMon", String(100), nullable=False)
    group_id: Mapped[int | None] = mapped_column(
        "MaNhomMon",
        BigInteger,
        ForeignKey("NHOM_MON.MaNhomMon", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    image_url: Mapped[str | None] = mapped_column("HinhAnh", String(500), nullable=True)
    missing_recipe: Mapped[bool] = mapped_column("ChuaCoCongThuc", default=True, nullable=False)
    # FR-CAT-26: the manager's pause is independent of the derived shortage state.
    manual_paused: Mapped[bool] = mapped_column("TamDungThuCong", default=False, nullable=False)
    is_deleted: Mapped[bool] = mapped_column("DaXoa", default=False, nullable=False)


class DishPortion(Base):
    """Derived, stored portion count the order screen reads instead of recomputing it."""

    __tablename__ = "SO_SUAT_KHA_DUNG"
    dish_id: Mapped[int] = mapped_column(
        "MaMon",
        BigInteger,
        ForeignKey("MON_AN.MaMon", ondelete="CASCADE", onupdate="RESTRICT"),
        primary_key=True,
        autoincrement=False,
    )
    # NULL: the dish has no recipe in force, so it is never reported as out of stock.
    portions: Mapped[int | None] = mapped_column("SoSuat", Integer, nullable=True)
    version: Mapped[int] = mapped_column("PhienBan", BigInteger, nullable=False, default=0)
    computed_at: Mapped[datetime] = mapped_column(
        "ThoiDiemTinh", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )


class DishPriceVersion(Base):
    __tablename__ = "LICH_SU_GIA_MON"
    id: Mapped[int] = mapped_column(
        "MaPhienBanGia", BigInteger, primary_key=True, autoincrement=True
    )
    dish_id: Mapped[int] = mapped_column(
        "MaMon",
        BigInteger,
        ForeignKey("MON_AN.MaMon", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=False,
    )
    price: Mapped[Decimal] = mapped_column("GiaBan", DECIMAL(18, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        "ThoiDiemTao", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )
    business_date: Mapped[date] = mapped_column("BusinessDateApDung", Date, nullable=False)
    effective_from: Mapped[datetime | None] = mapped_column(
        "ThoiDiemHieuLuc", DateTime3, nullable=True
    )
    effective_to: Mapped[datetime | None] = mapped_column(
        "ThoiDiemHetHieuLuc", DateTime3, nullable=True
    )
    change_type: Mapped[str] = mapped_column(
        "LoaiThayDoi", String(20), nullable=False, default="Tạo mới"
    )
    status: Mapped[str] = mapped_column(
        "TrangThai", String(20), nullable=False, default="Chờ áp dụng"
    )
    created_by: Mapped[int | None] = mapped_column(
        "NguoiTao",
        BigInteger,
        ForeignKey("NGUOI_DUNG.MaNguoiDung", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    __table_args__ = (CheckConstraint("GiaBan > 0", name="price_positive"),)


class Recipe(Base):
    __tablename__ = "CONG_THUC"
    id: Mapped[int] = mapped_column("MaCongThuc", BigInteger, primary_key=True, autoincrement=True)
    dish_id: Mapped[int] = mapped_column(
        "MaMon",
        BigInteger,
        ForeignKey("MON_AN.MaMon", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=False,
    )
    business_date: Mapped[date] = mapped_column("BusinessDateApDung", Date, nullable=False)
    effective_from: Mapped[datetime | None] = mapped_column(
        "ThoiDiemHieuLuc", DateTime3, nullable=True
    )
    effective_to: Mapped[datetime | None] = mapped_column(
        "ThoiDiemHetHieuLuc", DateTime3, nullable=True
    )
    change_type: Mapped[str] = mapped_column(
        "LoaiThayDoi", String(20), nullable=False, default="Tạo mới"
    )
    status: Mapped[str] = mapped_column(
        "TrangThai", String(20), nullable=False, default="Chờ áp dụng"
    )
    created_by: Mapped[int | None] = mapped_column(
        "NguoiTao",
        BigInteger,
        ForeignKey("NGUOI_DUNG.MaNguoiDung", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=True,
    )
    version_number: Mapped[int] = mapped_column("SoPhienBan", Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        "ThoiDiemTao", DateTime3, default=clock_now, server_default=func.now(), nullable=False
    )


class RecipeItem(Base):
    __tablename__ = "CHI_TIET_CONG_THUC"
    recipe_id: Mapped[int] = mapped_column(
        "MaCongThuc",
        BigInteger,
        ForeignKey("CONG_THUC.MaCongThuc", ondelete="CASCADE", onupdate="RESTRICT"),
        primary_key=True,
    )
    ingredient_id: Mapped[int] = mapped_column(
        "MaNguyenLieu",
        BigInteger,
        ForeignKey("NGUYEN_LIEU.MaNguyenLieu", ondelete="RESTRICT", onupdate="RESTRICT"),
        primary_key=True,
    )
    quantity: Mapped[Decimal] = mapped_column("DinhLuong", DECIMAL(18, 6), nullable=False)
    __table_args__ = (CheckConstraint("DinhLuong > 0", name="quantity_positive"),)
