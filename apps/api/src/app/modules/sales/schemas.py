"""Schemas for sales module — Task 1."""

from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.modules.catalog.schemas import DishPortionOut


class ReleaseTableIn(BaseModel):
    order_id: int | None = Field(..., gt=0)


class OrderLineIn(BaseModel):
    dish_id: int = Field(alias="MaMon")
    quantity: int = Field(default=1, ge=1, alias="SoLuong")
    note: str | None = Field(default=None, alias="GhiChu")
    hold_id: int | None = None
    model_config = {"populate_by_name": True}


class SubmitOrderIn(BaseModel):
    table_id: int | None = Field(default=None, alias="MaBan")
    order_type: str = Field(default="Tại chỗ", alias="LoaiDon")
    lines: list[OrderLineIn] = Field(min_length=1)
    request_id: str | None = Field(default=None, max_length=36)
    confirm_expired: bool = Field(default=False, alias="XacNhanHetHan")
    # Handoff 2026-11-29: the paid order still holding the table, when adding after payment.
    paid_order_id: int | None = Field(default=None, alias="MaOrderDaThanhToan")
    model_config = {"populate_by_name": True}


class OrderLineOut(BaseModel):
    MaChiTietOrder: int
    MaMon: int
    SoLuong: int
    DonGia: float
    MaPhienBanGia: int | None = None
    MaCongThuc: int | None = None
    GhiChu: str | None = None
    TrangThai: str


class SubmitOrderOut(BaseModel):
    MaOrder: int
    MaOrderHienThi: str
    MaBan: int | None
    TrangThai: str
    lines: list[OrderLineOut]
    rejected: list[dict] = []


class AddLineIn(BaseModel):
    dish_id: int
    quantity: int = Field(ge=1)
    note: str | None = None
    hold_id: int | None = None
    request_line_id: str | None = Field(default=None, max_length=36)


class AddLinesIn(BaseModel):
    lines: list[AddLineIn] = Field(min_length=1)
    confirm_expired: bool = Field(default=False, alias="XacNhanHetHan")
    model_config = {"populate_by_name": True}


class UpdateLineIn(BaseModel):
    quantity: int = Field(ge=1)


class HoldCreate(BaseModel):
    selection_code: str | None = Field(default=None, max_length=36)
    table_id: int | None = None
    order_id: int | None = None
    paid_order_id: int | None = None
    dish_id: int
    quantity: int = Field(default=1, ge=1)
    note: str | None = Field(default=None, max_length=500)


class HoldUpdate(BaseModel):
    """FR-SALE-08: change the quantity, the note, or both, of a line not sent yet."""

    quantity: int | None = Field(default=None, ge=1)
    note: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def something_to_change(self) -> "HoldUpdate":
        if self.quantity is None and "note" not in self.model_fields_set:
            raise ValueError("Cần số lượng hoặc ghi chú để cập nhật.")
        return self


class HoldReleaseIn(BaseModel):
    """Release every unsent hold of one selection (FR-SALE-08)."""

    selection_code: str | None = Field(default=None, max_length=36)
    order_id: int | None = None


class HoldOut(BaseModel):
    MaGiuCho: int
    MaLuotChon: str
    MaBan: int | None
    MaMon: int
    TenMon: str | None = None
    SoLuong: int
    GhiChu: str | None
    ThoiDiemHetHan: datetime
    TrangThai: str
    DonGia: float | None = None
    MaPhienBanGia: int | None = None
    MaCongThuc: int | None = None
    # Handoff 2026-11-28: fresh counts of the dishes this change affected.
    SoSuatMon: list[DishPortionOut] = []


class EInvoiceBuyerIn(BaseModel):
    """Optional buyer; all empty means a retail guest (validated in `einvoice.clean_buyer`)."""

    HoTen: str | None = Field(default=None, max_length=100)
    TenDonVi: str | None = Field(default=None, max_length=200)
    MaSoThue: str | None = Field(default=None, max_length=20)
    DiaChi: str | None = Field(default=None, max_length=300)
    Email: str | None = Field(default=None, max_length=100)


class EInvoiceIssueIn(BaseModel):
    NguoiMua: EInvoiceBuyerIn | None = None


class EInvoiceEmailIn(BaseModel):
    """Gửi lại email: the address may be corrected; the invoice itself is not re-issued."""

    Email: str = Field(max_length=100)
