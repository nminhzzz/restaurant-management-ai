"""Electronic-invoice providers (handoff 2026-11-28).

Only a sandbox simulator exists until the team picks a provider. A real connector
implements `EInvoiceProvider` and must honour the same contract:

* `issue` is keyed by the caller's fixed reference: sending one reference twice must not
  create a second invoice at the provider;
* `lookup` finds an invoice by that reference, so a lost reply is resolved by asking
  instead of sending again;
* `pdf` returns the provider's own rendering of the issued invoice.

Keys come from settings; neither keys nor buyer data are logged here.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from app.core.config import get_settings
from app.shared import business_date


class ProviderRejected(Exception):
    """The provider answered and refused: nothing was issued."""


class ProviderTimeout(Exception):
    """No answer in time: the invoice may or may not exist at the provider."""


@dataclass(frozen=True)
class IssuedInvoice:
    transaction_id: str
    template: str
    series: str
    number: str
    issued_at: datetime
    lookup_code: str | None


class EInvoiceProvider(Protocol):
    name: str
    sandbox: bool

    async def issue(self, reference: str, request: dict[str, Any]) -> IssuedInvoice: ...

    async def lookup(self, reference: str) -> IssuedInvoice | None: ...

    async def pdf(self, reference: str, request: dict[str, Any]) -> bytes: ...


class SimulatorProvider:
    """In-process sandbox: issues numbered invoices and renders a labelled test PDF.

    `EINVOICE_SIMULATOR_MODE` drives the failure cases the acceptance tests need:
    `error` refuses every request, `timeout` accepts the invoice but loses the reply.
    """

    name = "simulator"
    sandbox = True

    def __init__(self) -> None:
        self._issued: dict[str, IssuedInvoice] = {}

    async def issue(self, reference: str, request: dict[str, Any]) -> IssuedInvoice:
        mode = get_settings().einvoice_simulator_mode
        if mode == "error":
            raise ProviderRejected("Sandbox từ chối hóa đơn (chế độ giả lập lỗi).")
        invoice = self._issued.get(reference)
        if invoice is None:
            invoice = IssuedInvoice(
                transaction_id=f"SIM-{reference}",
                template=str(request["MauSo"]),
                series=str(request["KyHieu"]),
                # Numbered by the internal invoice id: unique, and the same after a restart.
                number=f"{int(request['MaHoaDon']):08d}",
                issued_at=business_date.now(),
                lookup_code=f"TC{int(request['MaHoaDon']):010d}",
            )
            self._issued[reference] = invoice
        if mode == "timeout":
            raise ProviderTimeout("Sandbox không phản hồi (chế độ giả lập timeout).")
        return invoice

    async def lookup(self, reference: str) -> IssuedInvoice | None:
        return self._issued.get(reference)

    async def pdf(self, reference: str, request: dict[str, Any]) -> bytes:
        invoice = self._issued.get(reference)
        if invoice is None:
            raise ProviderRejected("Không tìm thấy hóa đơn tại sandbox.")
        return render_pdf(request, invoice, sandbox=True)


_simulator = SimulatorProvider()


def get_provider() -> EInvoiceProvider:
    # `einvoice_provider` only admits "simulator" until a real connector is added.
    return _simulator


# --- PDF -----------------------------------------------------------------------------

_FONTS = Path(__file__).resolve().parent.parent / "einvoice_fonts"


def _vnd(value: Any) -> str:
    return f"{Decimal(str(value)):,.0f}".replace(",", ".")


def render_pdf(request: dict[str, Any], invoice: IssuedInvoice, *, sandbox: bool) -> bytes:
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.add_font("DejaVu", "", str(_FONTS / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(_FONTS / "DejaVuSans-Bold.ttf"))
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    width = pdf.epw

    pdf.set_font("DejaVu", "B", 15)
    pdf.cell(width, 9, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG", align="C", new_x="LMARGIN", new_y="NEXT")
    if sandbox:
        pdf.set_text_color(200, 0, 0)
        pdf.set_font("DejaVu", "B", 11)
        pdf.cell(
            width,
            7,
            "HÓA ĐƠN THỬ NGHIỆM - KHÔNG CÓ GIÁ TRỊ PHÁP LÝ",
            align="C",
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.set_text_color(0, 0, 0)
    pdf.set_font("DejaVu", "", 10)
    pdf.cell(
        width,
        6,
        f"Mẫu số: {invoice.template}   Ký hiệu: {invoice.series}   Số: {invoice.number}",
        align="C",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    issued = invoice.issued_at
    pdf.cell(
        width,
        6,
        f"Ngày {issued.day:02d} tháng {issued.month:02d} năm {issued.year}",
        align="C",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(3)

    seller = request.get("NguoiBan") or {}
    buyer = request.get("NguoiMua") or {}
    rows = [
        ("Đơn vị bán hàng", seller.get("Ten") or ""),
        ("Mã số thuế", seller.get("MaSoThue") or ""),
        ("Địa chỉ", seller.get("DiaChi") or ""),
    ]
    if buyer.get("KhachLe"):
        rows.append(("Người mua", "Khách lẻ không lấy hóa đơn"))
    else:
        rows += [
            ("Họ tên người mua", buyer.get("HoTen") or ""),
            ("Tên đơn vị", buyer.get("TenDonVi") or ""),
            ("Mã số thuế", buyer.get("MaSoThue") or ""),
            ("Địa chỉ", buyer.get("DiaChi") or ""),
        ]
    rows.append(("Hình thức thanh toán", request.get("PhuongThucThanhToan") or ""))
    for label, value in rows:
        pdf.set_font("DejaVu", "B", 10)
        pdf.cell(45, 6, f"{label}:")
        pdf.set_font("DejaVu", "", 10)
        pdf.multi_cell(width - 45, 6, str(value), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    columns = [
        ("STT", 10, "C"),
        ("Tên hàng hóa, dịch vụ", 62, "L"),
        ("ĐVT", 14, "C"),
        ("SL", 12, "R"),
        ("Đơn giá", 30, "R"),
        ("Thành tiền", width - 128, "R"),
    ]
    pdf.set_font("DejaVu", "B", 9)
    for title, size, _ in columns:
        pdf.cell(size, 7, title, border=1, align="C")
    pdf.ln()
    pdf.set_font("DejaVu", "", 9)
    for line in request.get("lines", []):
        values = [
            str(line["STT"]),
            str(line["TenMon"]),
            str(line["DonViTinh"]),
            str(line["SoLuong"]),
            _vnd(line["DonGiaChuaThue"]),
            _vnd(line["ThanhTienChuaThue"]),
        ]
        for (_, size, align), value in zip(columns, values, strict=True):
            pdf.cell(size, 7, value, border=1, align=align)
        pdf.ln()

    pdf.ln(2)
    totals = [
        ("Cộng tiền hàng", request["TongTienChuaThue"]),
        (f"Thuế suất GTGT {request['ThueSuat']}% - Tiền thuế", request["TongTienThue"]),
        ("Tổng tiền thanh toán", request["TongTien"]),
    ]
    for label, value in totals:
        pdf.set_font("DejaVu", "B", 10)
        pdf.cell(width - 40, 7, label, align="R")
        pdf.cell(40, 7, f"{_vnd(value)} đ", align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("DejaVu", "", 10)
    pdf.multi_cell(
        width,
        6,
        f"Số tiền viết bằng chữ: {request.get('TongTienBangChu', '')}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(4)
    pdf.set_font("DejaVu", "", 9)
    if invoice.lookup_code:
        pdf.cell(width, 6, f"Mã tra cứu: {invoice.lookup_code}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(
        width,
        6,
        f"Mã tham chiếu: {request.get('MaThamChieu', '')}"
        f" - Order {request.get('MaOrderHienThi', '')}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    return bytes(pdf.output())
