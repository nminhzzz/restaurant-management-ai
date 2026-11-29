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

    pdf = FPDF(format=(80, 210))
    pdf.set_margins(4, 5, 4)
    pdf.set_auto_page_break(auto=True, margin=5)
    pdf.add_font("DejaVu", "", str(_FONTS / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(_FONTS / "DejaVuSans-Bold.ttf"))
    pdf.add_page()
    width = pdf.epw

    seller = request.get("NguoiBan") or {}
    buyer = request.get("NguoiMua") or {}
    pdf.set_font("DejaVu", "B", 12)
    pdf.multi_cell(
        width, 5, seller.get("Ten") or "Nhà hàng", align="C", new_x="LMARGIN", new_y="NEXT"
    )
    pdf.set_font("DejaVu", "", 8)
    tax_code = seller.get("MaSoThue")
    for value in (seller.get("DiaChi"), f"MST: {tax_code}" if tax_code else None):
        if value:
            pdf.multi_cell(width, 4, str(value), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("DejaVu", "B", 10)
    pdf.cell(width, 5, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG", align="C", new_x="LMARGIN", new_y="NEXT")
    if sandbox:
        pdf.set_font("DejaVu", "B", 7.5)
        pdf.cell(width, 4, "HÓA ĐƠN THỬ NGHIỆM", align="C", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("DejaVu", "", 8)
    issued = invoice.issued_at
    rows = [
        ("Số hóa đơn", invoice.number),
        ("Ngày xuất", f"{issued:%d/%m/%Y %H:%M}"),
        ("Đơn hàng", request.get("MaOrderHienThi")),
        ("Thanh toán", request.get("PhuongThucThanhToan")),
    ]
    if buyer.get("KhachLe"):
        rows.append(("Người mua", "Khách lẻ"))
    else:
        rows += [
            ("Người mua", buyer.get("HoTen")),
            ("Tên đơn vị", buyer.get("TenDonVi")),
            ("MST người mua", buyer.get("MaSoThue")),
            ("Địa chỉ người mua", buyer.get("DiaChi")),
        ]
    for label, value in rows:
        if value:
            pdf.multi_cell(width, 4, f"{label}: {value}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    pdf.set_font("DejaVu", "", 7)
    # The table wraps long dish names and repeats its headings on a new page.
    with pdf.table(
        width=width,
        col_widths=(6, 23, 7, 5, 15, 16),
        text_align=("CENTER", "LEFT", "CENTER", "RIGHT", "RIGHT", "RIGHT"),
        line_height=3.6,
        padding=(0.65, 0.55),
    ) as table:
        table.row(("#", "Tên món", "ĐVT", "SL", "Đơn giá", "Thành tiền"))
        for line in request.get("lines", []):
            table.row(
                (
                    str(line["STT"]),
                    str(line["TenMon"]),
                    str(line["DonViTinh"]),
                    str(line["SoLuong"]),
                    _vnd(line["DonGiaChuaThue"]),
                    _vnd(line["ThanhTienChuaThue"]),
                )
            )
    pdf.set_font("DejaVu", "", 7)
    pdf.cell(width, 4, "Đơn giá và thành tiền chưa gồm thuế GTGT.", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    totals = [
        ("Cộng tiền hàng", request["TongTienChuaThue"]),
        (f"Thuế GTGT {request['ThueSuat']}%", request["TongTienThue"]),
        ("Tổng thanh toán", request["TongTien"]),
    ]
    if pdf.will_page_break(17):
        pdf.add_page()
    for label, value in totals:
        is_total = label == "Tổng thanh toán"
        pdf.set_font("DejaVu", "B" if is_total else "", 9 if is_total else 8)
        pdf.cell(width - 27, 5, label)
        pdf.cell(27, 5, f"{_vnd(value)} đ", align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("DejaVu", "", 8)
    pdf.multi_cell(
        width,
        4,
        f"Số tiền bằng chữ: {request.get('TongTienBangChu', '')}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(2)
    if invoice.lookup_code:
        pdf.multi_cell(
            width, 4, f"Mã tra cứu: {invoice.lookup_code}", new_x="LMARGIN", new_y="NEXT"
        )
    pdf.multi_cell(
        width,
        4,
        f"Mã tham chiếu: {request.get('MaThamChieu', '')}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    return bytes(pdf.output())
