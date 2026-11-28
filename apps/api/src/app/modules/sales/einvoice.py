"""Issue an electronic invoice for a paid order (handoff 2026-11-28).

Flow: the payment freezes the sale in `HOA_DON.NoiDungChup`; the cashier confirms in a
popup; one `HOA_DON_DIEN_TU` row with a fixed reference is committed as "Chờ phát hành"
before the provider is called. The reply is stored on that row, a lost reply is looked up
by the reference before anything is sent again, and the provider's PDF is kept so a
reprint opens exactly what was issued. An issuing failure never touches the payment.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import BusinessRuleError, ConflictError, NotFoundError
from app.modules.sales.gateways.einvoice import (
    IssuedInvoice,
    ProviderRejected,
    ProviderTimeout,
    get_provider,
)
from app.modules.sales.models import ElectronicInvoice, Invoice, Order
from app.shared import business_date
from app.shared.enums import OrderStatus

logger = logging.getLogger(__name__)

NOT_ISSUED = "Chưa phát hành"
PENDING = "Chờ phát hành"
ISSUED = "Đã phát hành"
FAILED = "Phát hành lỗi"
UNKNOWN = "Chưa rõ kết quả"

_TAX_CODE = re.compile(r"^\d{10}(-\d{3})?$|^\d{12}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# --- request payload -----------------------------------------------------------------


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


_DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


def _three(n: int, full: bool) -> str:
    hundreds, rest = divmod(n, 100)
    tens, ones = divmod(rest, 10)
    words: list[str] = []
    if full or hundreds:
        words += [_DIGITS[hundreds], "trăm"]
    if tens > 1:
        words += [_DIGITS[tens], "mươi"]
        if ones == 1:
            words.append("mốt")
        elif ones == 5:
            words.append("lăm")
        elif ones:
            words.append(_DIGITS[ones])
    elif tens == 1:
        words.append("mười")
        if ones == 5:
            words.append("lăm")
        elif ones:
            words.append(_DIGITS[ones])
    elif ones:
        if words:
            words.append("lẻ")
        words.append(_DIGITS[ones])
    return " ".join(words)


def amount_in_words(amount: Decimal) -> str:
    """Vietnamese reading of a whole-đồng amount, as printed on the invoice."""
    n = int(_money(amount))
    if n == 0:
        return "Không đồng"
    groups: list[int] = []
    while n:
        n, group = divmod(n, 1000)
        groups.append(group)
    units = ["", "nghìn", "triệu", "tỷ", "nghìn tỷ", "triệu tỷ"]
    words: list[str] = []
    for index in range(len(groups) - 1, -1, -1):
        group = groups[index]
        if group == 0:
            continue
        text = _three(group, full=index != len(groups) - 1)
        words.append(f"{text} {units[index]}".strip())
    sentence = " ".join(words)
    return sentence[0].upper() + sentence[1:] + " đồng"


def clean_buyer(buyer: dict[str, Any] | None) -> dict[str, Any]:
    """Retail by default; a tax code needs the company name and address with it."""
    fields = {
        key: (str(buyer.get(key) or "").strip() if buyer else "")
        for key in ("HoTen", "TenDonVi", "MaSoThue", "DiaChi", "Email")
    }
    if not any(fields.values()):
        return {"KhachLe": True}
    if fields["MaSoThue"]:
        if not _TAX_CODE.match(fields["MaSoThue"]):
            raise BusinessRuleError("Mã số thuế phải gồm 10 số, 10 số kèm -xxx, hoặc 12 số.")
        if not fields["TenDonVi"] or not fields["DiaChi"]:
            raise BusinessRuleError("Có mã số thuế thì cần tên đơn vị và địa chỉ người mua.")
    if fields["Email"] and not _EMAIL.match(fields["Email"]):
        raise BusinessRuleError("Email người mua không hợp lệ.")
    if not (fields["HoTen"] or fields["TenDonVi"]):
        raise BusinessRuleError("Cần họ tên người mua hoặc tên đơn vị.")
    return {"KhachLe": False, **{key: value or None for key, value in fields.items()}}


def build_request(invoice: Invoice, buyer: dict[str, Any], reference: str) -> dict[str, Any]:
    """The provider payload, built only from what the payment froze (never live prices)."""
    snapshot = invoice.snapshot
    if not snapshot or not snapshot.get("lines"):
        raise BusinessRuleError(
            "Hóa đơn này không có dữ liệu bán hàng đã chốt, không phát hành điện tử được."
        )
    settings = get_settings()
    rate = Decimal(str(settings.einvoice_vat_rate))
    divisor = 1 + rate / 100
    lines: list[dict[str, Any]] = []
    total = pre_tax_total = Decimal(0)
    for index, line in enumerate(snapshot["lines"], start=1):
        try:
            quantity = int(line["SoLuong"])
            gross = _money(Decimal(str(line["DonGia"])) * quantity)
        except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
            raise BusinessRuleError(
                "Dữ liệu bán hàng đã chốt thiếu số lượng hoặc đơn giá; cần Quản lý kiểm tra."
            ) from exc
        pre_tax = _money(gross / divisor)
        lines.append(
            {
                "STT": index,
                "TenMon": line.get("TenMon") or f"Món #{line.get('MaMon')}",
                "DonViTinh": "Suất",
                "SoLuong": quantity,
                "DonGiaChuaThue": str((pre_tax / quantity).quantize(Decimal("0.01"))),
                "ThanhTienChuaThue": str(pre_tax),
                "TienThue": str(gross - pre_tax),
                "ThanhTien": str(gross),
            }
        )
        total += gross
        pre_tax_total += pre_tax
    frozen_total = _money(Decimal(str(snapshot.get("TongTien", total))))
    if frozen_total != total:
        raise BusinessRuleError("Tổng tiền đã chốt không khớp các dòng món; cần Quản lý kiểm tra.")
    return {
        "MaThamChieu": reference,
        "MaHoaDon": invoice.id,
        "SoHoaDonNoiBo": invoice.invoice_number,
        "MaOrderHienThi": snapshot.get("MaOrderHienThi"),
        "MoiTruong": settings.einvoice_environment,
        "MauSo": settings.einvoice_template,
        "KyHieu": settings.einvoice_series,
        "NguoiBan": {
            "Ten": snapshot.get("TenNhaHang"),
            "MaSoThue": settings.einvoice_seller_tax_code,
            "DiaChi": snapshot.get("DiaChi"),
        },
        "NguoiMua": buyer,
        "PhuongThucThanhToan": snapshot.get("PhuongThucThanhToan"),
        "ThueSuat": format(rate.normalize(), "f"),
        "lines": lines,
        "TongTienChuaThue": str(pre_tax_total),
        "TongTienThue": str(total - pre_tax_total),
        "TongTien": str(total),
        "TongTienBangChu": amount_in_words(total),
    }


def _reference(invoice: Invoice) -> str:
    # Fixed per paid invoice and per environment, so sandbox numbers never meet live ones.
    prefix = "RMSB" if get_settings().einvoice_environment == "sandbox" else "RM"
    return f"{prefix}-{invoice.id}"


# --- reads ---------------------------------------------------------------------------


async def _paid_invoice(session: AsyncSession, order_id: int, *, lock: bool) -> Invoice:
    order = await session.get(Order, order_id)
    if order is None:
        raise NotFoundError("Order không tồn tại.")
    if order.status != OrderStatus.DA_THANH_TOAN.value:
        raise BusinessRuleError("Chỉ phát hành hóa đơn điện tử cho đơn đã thanh toán.")
    statement = select(Invoice).where(Invoice.order_id == order_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    invoice = (await session.execute(statement)).scalar_one_or_none()
    if invoice is None:
        raise BusinessRuleError("Đơn đã thanh toán nhưng chưa có hóa đơn bán hàng.")
    return invoice


async def _record(
    session: AsyncSession, invoice_id: int, *, lock: bool = False
) -> ElectronicInvoice | None:
    statement = select(ElectronicInvoice).where(ElectronicInvoice.invoice_id == invoice_id)
    if lock:
        statement = statement.with_for_update()
    return (
        await session.execute(statement.execution_options(populate_existing=True))
    ).scalar_one_or_none()


async def view(session: AsyncSession, order_id: int) -> dict[str, Any]:
    """What the paid screen and the popup show: status, and the content to be issued."""
    invoice = await _paid_invoice(session, order_id, lock=False)
    record = await _record(session, invoice.id)
    if record is None:
        content = build_request(invoice, {"KhachLe": True}, _reference(invoice))
        return _out(None, content)
    return _out(record, record.request)


def _out(record: ElectronicInvoice | None, content: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    sandbox = (record.environment if record else settings.einvoice_environment) == "sandbox"
    return {
        "TrangThai": record.status if record else NOT_ISSUED,
        "ThuNghiem": sandbox,
        "MaThamChieu": record.reference if record else None,
        "MauSo": record.template if record else None,
        "KyHieu": record.series if record else None,
        "SoHoaDon": record.number if record else None,
        "ThoiDiemPhatHanh": record.issued_at if record else None,
        "MaTraCuu": record.lookup_code if record else None,
        "Loi": record.error if record else None,
        # Issued is enough: a PDF the provider did not hand over yet is fetched on opening.
        "CoPdf": bool(record and record.status == ISSUED),
        "NoiDung": {
            key: content.get(key)
            for key in (
                "NguoiBan",
                "NguoiMua",
                "PhuongThucThanhToan",
                "ThueSuat",
                "lines",
                "TongTienChuaThue",
                "TongTienThue",
                "TongTien",
                "TongTienBangChu",
                "MaOrderHienThi",
            )
        },
    }


# --- provider calls ------------------------------------------------------------------


async def _with_timeout[T](call: Awaitable[T]) -> T:
    try:
        return await asyncio.wait_for(call, timeout=get_settings().einvoice_timeout_seconds)
    except TimeoutError as exc:
        raise ProviderTimeout("Dịch vụ hóa đơn điện tử phản hồi chậm.") from exc


async def _store_issued(
    session: AsyncSession, record_id: int, issued: IssuedInvoice
) -> ElectronicInvoice:
    record = await session.get(
        ElectronicInvoice, record_id, with_for_update=True, populate_existing=True
    )
    assert record is not None
    if record.status != ISSUED:
        record.status = ISSUED
        record.provider_transaction_id = issued.transaction_id
        record.template = issued.template
        record.series = issued.series
        record.number = issued.number
        record.issued_at = issued.issued_at
        record.lookup_code = issued.lookup_code
        record.error = None
    # The provider has issued it: record that before anything else can fail.
    await session.commit()
    reference = record.reference
    if record.pdf is None:
        try:
            await _fetch_pdf(session, record_id)
        except Exception:
            # Still issued; the PDF is fetched again when someone opens it.
            await session.rollback()
            logger.warning("E-invoice %s issued but its PDF is not available yet", reference)
        record = await session.get(ElectronicInvoice, record_id, populate_existing=True)
        assert record is not None
    return record


async def _fetch_pdf(session: AsyncSession, record_id: int) -> bytes:
    record = await session.get(ElectronicInvoice, record_id, populate_existing=True)
    assert record is not None
    content = await _with_timeout(get_provider().pdf(record.reference, record.request))
    record = await session.get(
        ElectronicInvoice, record_id, with_for_update=True, populate_existing=True
    )
    assert record is not None
    if record.pdf is None:
        record.pdf = content
    await session.commit()
    return record.pdf


async def _mark(
    session: AsyncSession, record_id: int, status: str, error: str
) -> ElectronicInvoice:
    record = await session.get(
        ElectronicInvoice, record_id, with_for_update=True, populate_existing=True
    )
    assert record is not None
    if record.status != ISSUED:
        record.status = status
        record.error = error[:500]
    await session.commit()
    return record


async def _send(session: AsyncSession, record: ElectronicInvoice) -> ElectronicInvoice:
    """Call the provider for a request already committed as "Chờ phát hành"."""
    provider = get_provider()
    record_id, reference, request = record.id, record.reference, record.request
    try:
        issued = await _with_timeout(provider.issue(reference, request))
    except ProviderTimeout:
        logger.warning("E-invoice %s: no reply from the provider", reference)
        return await _mark(
            session,
            record_id,
            UNKNOWN,
            "Không nhận được phản hồi; bấm Kiểm tra trạng thái trước khi thử lại.",
        )
    except ProviderRejected as exc:
        logger.warning("E-invoice %s refused by the provider", reference)
        return await _mark(session, record_id, FAILED, str(exc))
    except Exception:
        # A connector fault after sending: the provider may hold the invoice already.
        logger.exception("E-invoice %s: unexpected provider failure", reference)
        await session.rollback()
        return await _mark(
            session,
            record_id,
            UNKNOWN,
            "Lỗi khi gọi nhà cung cấp; bấm Kiểm tra trạng thái trước khi thử lại.",
        )
    return await _store_issued(session, record_id, issued)


async def _lookup(reference: str) -> IssuedInvoice | None:
    return await _with_timeout(get_provider().lookup(reference))


# --- commands ------------------------------------------------------------------------


async def issue(
    session: AsyncSession, order_id: int, buyer: dict[str, Any] | None, *, actor_id: int
) -> dict[str, Any]:
    """Confirm and issue; repeated or concurrent calls never make a second invoice."""
    invoice = await _paid_invoice(session, order_id, lock=True)
    record = await _record(session, invoice.id, lock=True)
    if record is not None:
        if record.status in (ISSUED, PENDING):
            # Done already, or another request is talking to the provider right now.
            await session.commit()
            return _out(record, record.request)
        # FAILED or UNKNOWN: ask the provider first; send again only if it has nothing.
        record.attempts += 1
        record.status = PENDING
        record.issued_by = actor_id
        await session.commit()
        try:
            found = await _lookup(record.reference)
        except ProviderTimeout:
            record = await _mark(
                session, record.id, UNKNOWN, "Chưa tra cứu được trạng thái tại nhà cung cấp."
            )
            return _out(record, record.request)
        if found is not None:
            record = await _store_issued(session, record.id, found)
        else:
            record = await _send(session, record)
        return _out(record, record.request)

    request = build_request(invoice, clean_buyer(buyer), _reference(invoice))
    settings = get_settings()
    record = ElectronicInvoice(
        invoice_id=invoice.id,
        reference=request["MaThamChieu"],
        provider=get_provider().name,
        environment=settings.einvoice_environment,
        status=PENDING,
        request=request,
        attempts=1,
        issued_by=actor_id,
    )
    session.add(record)
    try:
        await session.commit()
    except IntegrityError:
        # Another till created the request between our lock and insert.
        await session.rollback()
        existing = await _record(session, invoice.id)
        if existing is None:
            raise ConflictError("Không tạo được yêu cầu phát hành, vui lòng thử lại.") from None
        return _out(existing, existing.request)
    # Only now, with the request committed, is the provider called.
    record = await _send(session, record)
    return _out(record, record.request)


async def check(session: AsyncSession, order_id: int) -> dict[str, Any]:
    """Kiểm tra trạng thái: ask the provider about a pending or unknown request."""
    invoice = await _paid_invoice(session, order_id, lock=False)
    record = await _record(session, invoice.id)
    if record is None:
        raise BusinessRuleError("Đơn này chưa gửi yêu cầu phát hành.")
    if record.status not in (PENDING, UNKNOWN):
        return _out(record, record.request)
    record_id, reference = record.id, record.reference
    await session.commit()
    try:
        found = await _lookup(reference)
    except ProviderTimeout:
        record = await _mark(
            session, record_id, UNKNOWN, "Chưa tra cứu được trạng thái tại nhà cung cấp."
        )
        return _out(record, record.request)
    if found is not None:
        record = await _store_issued(session, record_id, found)
        return _out(record, record.request)
    # A send takes up to three provider calls (lookup, issue, PDF); a PENDING row older than
    # that belongs to a request that died. It becomes "unknown": Thử lại looks it up first.
    stale_after = timedelta(seconds=3 * get_settings().einvoice_timeout_seconds + 5)
    now = business_date.now().replace(tzinfo=None)
    if record.status == PENDING and record.updated_at.replace(tzinfo=None) + stale_after <= now:
        record = await _mark(
            session,
            record_id,
            UNKNOWN,
            "Nhà cung cấp chưa có hóa đơn này; có thể bấm Thử lại.",
        )
    return _out(record, record.request)


async def pdf(session: AsyncSession, order_id: int) -> tuple[str, bytes]:
    """The PDF of the issued invoice; the same bytes on every reprint."""
    invoice = await _paid_invoice(session, order_id, lock=False)
    record = await _record(session, invoice.id)
    if record is None or record.status != ISSUED:
        raise BusinessRuleError("Hóa đơn điện tử chưa phát hành thành công.")
    content = record.pdf
    if content is None:
        try:
            content = await _fetch_pdf(session, record.id)
        except (ProviderRejected, ProviderTimeout) as exc:
            raise BusinessRuleError("Chưa lấy được bản PDF từ nhà cung cấp, thử lại sau.") from exc
    # Provider-supplied values go into a header: keep only safe characters.
    name = re.sub(r"[^A-Za-z0-9-]", "", f"{record.series}-{record.number}")
    return f"hoa-don-{name}.pdf", content
