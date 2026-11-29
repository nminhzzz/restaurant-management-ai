"""Electronic invoice after payment (handoff 2026-11-28, bổ sung nghiệp vụ)."""

from datetime import timedelta
from decimal import Decimal
from typing import ClassVar

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.database import get_session
from app.core.security import create_access_token, hash_password
from app.main import app
from app.modules.catalog.models import (
    DiningTable,
    Dish,
    DishGroup,
    DishPriceVersion,
    Ingredient,
    Recipe,
    RecipeItem,
)
from app.modules.inventory.models import GoodsReceipt, GoodsReceiptLine, IngredientLot
from app.modules.sales import einvoice
from app.modules.sales.gateways import einvoice as gateway
from app.modules.sales.gateways import mailer as mail_gateway
from app.modules.sales.models import ElectronicInvoice
from app.modules.settings.models import User
from app.modules.settings.service import seed_reference_data
from app.shared import business_date
from app.shared.enums import VersionStatus

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def _fresh_sandbox(monkeypatch):
    """Each test gets an empty simulator: ids (and so references) restart per database."""
    provider = gateway.SimulatorProvider()
    monkeypatch.setattr(einvoice, "get_provider", lambda: provider)
    return provider


class FakeMailer:
    def __init__(self) -> None:
        self.sent: list[mail_gateway.Mail] = []
        self.failure: str | None = None

    async def send(self, mail: mail_gateway.Mail) -> None:
        if self.failure:
            raise mail_gateway.MailError(self.failure)
        self.sent.append(mail)


@pytest.fixture(autouse=True)
def mailer(monkeypatch):
    """No test reaches a real SMTP server."""
    fake = FakeMailer()
    monkeypatch.setattr(einvoice, "get_mailer", lambda: fake)
    return fake


def _mode(monkeypatch, mode: str) -> None:
    monkeypatch.setenv("EINVOICE_SIMULATOR_MODE", mode)
    get_settings.cache_clear()


async def _client(session):
    async def _get_session():
        yield session

    app.dependency_overrides[get_session] = _get_session
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _headers(session, role="CASHIER", username="thu_ngan_hddt"):
    await seed_reference_data(session)
    user = (
        await session.execute(select(User).where(User.username == username))
    ).scalar_one_or_none()
    if user is None:
        user = User(
            username=username,
            password_hash=hash_password("pass"),
            full_name=username,
            role_id=role,
            status="Hoạt động",
        )
        session.add(user)
        await session.commit()
    token = create_access_token(str(user.id), {"role": role, "username": username})
    return {"Authorization": f"Bearer {token}"}


async def _dish(session, group, ingredient, name, price):
    dish = Dish(name=name, group_id=group.id, is_deleted=False, missing_recipe=False)
    session.add(dish)
    await session.flush()
    bd = business_date.business_date_of(business_date.now())
    recipe = Recipe(
        dish_id=dish.id,
        business_date=bd,
        status=VersionStatus.HIEU_LUC.value,
        change_type="Tạo mới",
    )
    session.add_all(
        [
            DishPriceVersion(
                dish_id=dish.id,
                price=price,
                business_date=bd,
                status=VersionStatus.HIEU_LUC.value,
                change_type="Tạo mới",
            ),
            recipe,
        ]
    )
    await session.flush()
    session.add(RecipeItem(recipe_id=recipe.id, ingredient_id=ingredient.id, quantity=1))
    await session.flush()
    return dish


async def _paid_order(session, client, headers, *, pay=True):
    """Handoff example: 2 gà rang 80.000 đ + 1 cơm 20.000 đ = 180.000 đ."""
    group = DishGroup(name="Món chính", display_order=1, is_deleted=False)
    session.add(group)
    ingredient = Ingredient(name="NL", unit="suất", min_stock=0, stock_qty=50, is_deleted=False)
    session.add(ingredient)
    await session.flush()
    receipt = GoodsReceipt(supplier_id=None, status="Hiệu lực", receipt_date=business_date.now())
    session.add(receipt)
    await session.flush()
    line = GoodsReceiptLine(
        receipt_id=receipt.id, ingredient_id=ingredient.id, quantity=50, unit_price=1000
    )
    session.add(line)
    await session.flush()
    session.add(
        IngredientLot(
            ingredient_id=ingredient.id,
            receipt_line_id=line.id,
            quantity_remaining=50,
            status="Còn hạn",
            received_at=business_date.now(),
        )
    )
    rang = await _dish(session, group, ingredient, "Gà rang", 80000)
    com = await _dish(session, group, ingredient, "Cơm", 20000)
    table = DiningTable(name="Bàn 2", is_deleted=False, status="Trống")
    session.add(table)
    await session.commit()
    sent = await client.post(
        "/api/v1/sales/orders",
        json={
            "MaBan": table.id,
            "lines": [{"MaMon": rang.id, "SoLuong": 2}, {"MaMon": com.id, "SoLuong": 1}],
        },
        headers=headers,
    )
    assert sent.status_code == 201, sent.text
    order_id = sent.json()["MaOrder"]
    if pay:
        paid = await client.post(f"/api/v1/sales/orders/{order_id}/pay/cash", headers=headers)
        assert paid.status_code == 200, paid.text
    return order_id, rang


async def test_the_popup_shows_the_frozen_content_and_sends_nothing(session):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)

    shown = await client.get(f"/api/v1/sales/orders/{order_id}/e-invoice", headers=headers)

    assert shown.status_code == 200, shown.text
    body = shown.json()
    assert (body["TrangThai"], body["ThuNghiem"], body["CoPdf"]) == ("Chưa phát hành", True, False)
    content = body["NoiDung"]
    assert content["TongTien"] == "180000"
    # Prices include VAT 8%: each line is split, totals add up to what the guest paid.
    assert [line["ThanhTien"] for line in content["lines"]] == ["160000", "20000"]
    assert [line["ThanhTienChuaThue"] for line in content["lines"]] == ["148148", "18519"]
    assert (content["TongTienChuaThue"], content["TongTienThue"]) == ("166667", "13333")
    assert content["TongTienBangChu"] == "Một trăm tám mươi nghìn đồng"
    assert content["NguoiMua"] == {"KhachLe": True}
    assert await session.scalar(select(func.count()).select_from(ElectronicInvoice)) == 0


async def test_issuing_twice_makes_one_invoice_and_reprints_the_same_pdf(session):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"

    first = await client.post(url, json={}, headers=headers)
    second = await client.post(url, json={}, headers=headers)

    assert first.status_code == 200, first.text
    issued = first.json()
    assert issued["TrangThai"] == "Đã phát hành"
    assert (issued["MauSo"], issued["KyHieu"]) == ("1", "C26TSB")
    assert issued["SoHoaDon"] and issued["CoPdf"]
    assert second.json()["SoHoaDon"] == issued["SoHoaDon"]
    assert await session.scalar(select(func.count()).select_from(ElectronicInvoice)) == 1
    pdf = await client.get(f"{url}/pdf", headers=headers)
    again = await client.get(f"{url}/pdf", headers=headers)
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")
    assert again.content == pdf.content


async def test_a_price_change_after_payment_does_not_reach_the_invoice(session):
    client = await _client(session)
    headers = await _headers(session)
    order_id, rang = await _paid_order(session, client, headers)
    version = (
        await session.execute(select(DishPriceVersion).where(DishPriceVersion.dish_id == rang.id))
    ).scalar_one()
    version.price = Decimal(95000)
    await session.commit()

    issued = await client.post(
        f"/api/v1/sales/orders/{order_id}/e-invoice", json={}, headers=headers
    )

    assert issued.json()["NoiDung"]["TongTien"] == "180000"
    assert issued.json()["NoiDung"]["lines"][0]["ThanhTien"] == "160000"


async def test_unpaid_orders_and_other_roles_are_refused_before_sending(session):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers, pay=False)
    kitchen = await _headers(session, role="WAREHOUSE", username="kho_hddt")

    unpaid = await client.post(
        f"/api/v1/sales/orders/{order_id}/e-invoice", json={}, headers=headers
    )
    forbidden = await client.get(f"/api/v1/sales/orders/{order_id}/e-invoice", headers=kitchen)

    assert unpaid.status_code == 422
    assert forbidden.status_code == 403
    assert await session.scalar(select(func.count()).select_from(ElectronicInvoice)) == 0


async def test_a_company_buyer_needs_a_valid_tax_code_with_name_and_address(session):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"

    missing = await client.post(url, json={"NguoiMua": {"MaSoThue": "0101234567"}}, headers=headers)
    malformed = await client.post(
        url,
        json={"NguoiMua": {"MaSoThue": "12345", "TenDonVi": "Cty A", "DiaChi": "Hà Nội"}},
        headers=headers,
    )
    valid = await client.post(
        url,
        json={
            "NguoiMua": {
                "MaSoThue": "0101234567",
                "TenDonVi": "Công ty TNHH A",
                "DiaChi": "1 Tràng Tiền, Hà Nội",
                "Email": "ketoan@example.com",
            }
        },
        headers=headers,
    )

    assert missing.status_code == 422
    assert malformed.status_code == 422
    assert valid.status_code == 200, valid.text
    assert valid.json()["NoiDung"]["NguoiMua"]["TenDonVi"] == "Công ty TNHH A"


async def test_a_refusal_keeps_the_payment_and_can_be_retried(session, monkeypatch):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"
    _mode(monkeypatch, "error")

    failed = await client.post(url, json={}, headers=headers)

    assert failed.json()["TrangThai"] == "Phát hành lỗi"
    assert failed.json()["Loi"]
    order = await client.get(f"/api/v1/sales/orders/{order_id}", headers=headers)
    assert order.json()["TrangThai"] == "Đã thanh toán"
    assert (await client.get(f"{url}/pdf", headers=headers)).status_code == 422

    _mode(monkeypatch, "ok")
    retried = await client.post(url, json={}, headers=headers)

    assert retried.json()["TrangThai"] == "Đã phát hành"
    record = (await session.execute(select(ElectronicInvoice))).scalar_one()
    assert record.attempts == 2


async def test_a_lost_reply_is_looked_up_instead_of_issued_again(session, monkeypatch):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"
    _mode(monkeypatch, "timeout")

    lost = await client.post(url, json={}, headers=headers)

    assert lost.json()["TrangThai"] == "Chưa rõ kết quả"
    _mode(monkeypatch, "ok")
    checked = await client.post(f"{url}/check", headers=headers)
    assert checked.json()["TrangThai"] == "Đã phát hành"
    record = (await session.execute(select(ElectronicInvoice))).scalar_one()
    # Found by its reference: nothing was sent a second time.
    assert record.attempts == 1


def test_amounts_read_in_vietnamese():
    cases = {
        0: "Không đồng",
        21: "Hai mươi mốt đồng",
        115: "Một trăm mười lăm đồng",
        180000: "Một trăm tám mươi nghìn đồng",
        1005000: "Một triệu không trăm lẻ năm nghìn đồng",
        2500000000: "Hai tỷ năm trăm triệu đồng",
    }
    for amount, words in cases.items():
        assert einvoice.amount_in_words(Decimal(amount)) == words


async def test_a_request_left_pending_by_a_crash_can_be_recovered(session, _fresh_sandbox):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"
    shown = (await client.get(url, headers=headers)).json()
    invoice_id = (await session.execute(select(ElectronicInvoice.invoice_id))).first()
    assert invoice_id is None and shown["TrangThai"] == "Chưa phát hành"
    # The process died after committing the request and before calling the provider.
    from app.modules.sales.models import Invoice

    invoice = (await session.execute(select(Invoice))).scalar_one()
    session.add(
        ElectronicInvoice(
            invoice_id=invoice.id,
            reference=f"RMSB-{invoice.id}",
            provider="simulator",
            environment="sandbox",
            status="Chờ phát hành",
            request=einvoice.build_request(invoice, {"KhachLe": True}, f"RMSB-{invoice.id}"),
            attempts=1,
            updated_at=business_date.now().replace(tzinfo=None) - timedelta(minutes=5),
        )
    )
    await session.commit()

    checked = await client.post(f"{url}/check", headers=headers)
    retried = await client.post(url, json={}, headers=headers)

    assert checked.status_code == 200, checked.text
    assert checked.json()["TrangThai"] == "Chưa rõ kết quả"
    assert retried.json()["TrangThai"] == "Đã phát hành"


async def test_a_missing_pdf_is_fetched_when_the_invoice_is_opened(
    session, monkeypatch, _fresh_sandbox
):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"
    real_pdf = _fresh_sandbox.pdf

    async def _broken(*_args):
        raise RuntimeError("font missing")

    monkeypatch.setattr(_fresh_sandbox, "pdf", _broken)
    issued = await client.post(url, json={}, headers=headers)

    assert issued.json()["TrangThai"] == "Đã phát hành"
    assert issued.json()["CoPdf"] is True
    monkeypatch.setattr(_fresh_sandbox, "pdf", real_pdf)
    opened = await client.get(f"{url}/pdf", headers=headers)
    assert opened.status_code == 200
    assert opened.content.startswith(b"%PDF")


async def test_a_lookup_miss_keeps_an_unknown_result_unknown(session, monkeypatch, _fresh_sandbox):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"
    _mode(monkeypatch, "timeout")
    await client.post(url, json={}, headers=headers)
    _fresh_sandbox._issued.clear()

    checked = await client.post(f"{url}/check", headers=headers)

    assert checked.json()["TrangThai"] == "Chưa rõ kết quả"


async def test_a_ten_percent_rate_reads_as_ten(session, monkeypatch):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    monkeypatch.setenv("EINVOICE_VAT_RATE", "10")
    get_settings.cache_clear()

    shown = await client.get(f"/api/v1/sales/orders/{order_id}/e-invoice", headers=headers)

    assert shown.json()["NoiDung"]["ThueSuat"] == "10"


# --- mailing the PDF (handoff 2026-11-29) ---------------------------------------------

COMPANY = {
    "TenDonVi": "Công ty TNHH A",
    "MaSoThue": "0101234567",
    "DiaChi": "1 Tràng Tiền, Hà Nội",
}


async def test_a_company_that_only_prints_gets_its_details_and_no_mail(session, mailer):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"

    incomplete = await client.post(
        url, json={"NguoiMua": {"TenDonVi": "Công ty TNHH A"}}, headers=headers
    )
    issued = await client.post(url, json={"NguoiMua": COMPANY}, headers=headers)

    assert incomplete.status_code == 422
    assert issued.status_code == 200, issued.text
    body = issued.json()
    assert body["TrangThai"] == "Đã phát hành"
    assert body["NoiDung"]["NguoiMua"] == {
        "KhachLe": False,
        "HoTen": None,
        **COMPANY,
        "Email": None,
    }
    assert body["Email"] is None
    assert mailer.sent == []
    assert (await client.get(f"{url}/pdf", headers=headers)).status_code == 200


async def test_an_email_gets_exactly_the_stored_pdf_once(session, mailer):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"

    issued = await client.post(
        url, json={"NguoiMua": {"Email": " khach@example.com "}}, headers=headers
    )
    again = await client.post(url, json={}, headers=headers)

    body = issued.json()
    assert body["NoiDung"]["NguoiMua"] == {"KhachLe": True, "Email": "khach@example.com"}
    assert body["Email"]["DiaChi"] == "khach@example.com"
    assert body["Email"]["TrangThai"] == "Đã gửi"
    assert body["Email"]["ThoiDiemGui"]
    assert again.json()["Email"]["TrangThai"] == "Đã gửi"
    assert len(mailer.sent) == 1
    mail = mailer.sent[0]
    assert mail.to == "khach@example.com"
    assert mail.subject.startswith(f"Hóa đơn thử nghiệm C26TSB-{body['SoHoaDon']}")
    assert "không có giá trị pháp lý" in mail.body
    pdf = await client.get(f"{url}/pdf", headers=headers)
    assert mail.pdf == pdf.content
    assert mail.filename == f"hoa-don-C26TSB-{body['SoHoaDon']}.pdf"


async def test_a_mail_failure_keeps_the_invoice_and_resends_the_same_one(session, mailer):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"
    mailer.failure = "Máy chủ email từ chối địa chỉ người nhận."

    issued = await client.post(
        url, json={"NguoiMua": {**COMPANY, "Email": "ke-toan@exmaple.con"}}, headers=headers
    )

    body = issued.json()
    assert body["TrangThai"] == "Đã phát hành"
    assert body["Email"]["TrangThai"] == "Gửi lỗi"
    assert body["Email"]["Loi"] == "Máy chủ email từ chối địa chỉ người nhận."
    assert (await client.get(f"{url}/pdf", headers=headers)).status_code == 200

    mailer.failure = None
    bad = await client.post(f"{url}/email", json={"Email": "khong-hop-le"}, headers=headers)
    resent = await client.post(
        f"{url}/email", json={"Email": "ketoan@example.com"}, headers=headers
    )

    assert bad.status_code == 422
    assert resent.status_code == 200, resent.text
    assert resent.json()["Email"]["TrangThai"] == "Đã gửi"
    assert resent.json()["SoHoaDon"] == body["SoHoaDon"]
    assert [mail.to for mail in mailer.sent] == ["ketoan@example.com"]
    record = (await session.execute(select(ElectronicInvoice))).scalar_one()
    # One invoice, issued once; only the mail went twice.
    assert (record.attempts, record.email_attempts) == (1, 2)
    assert record.email_to == "ketoan@example.com"
    # The invoice content keeps the address it was issued with.
    assert record.request["NguoiMua"]["Email"] == "ke-toan@exmaple.con"


async def test_a_mail_is_sent_when_a_retried_invoice_finally_issues(session, monkeypatch, mailer):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"
    _mode(monkeypatch, "timeout")

    lost = await client.post(
        url, json={"NguoiMua": {"Email": "khach@example.com"}}, headers=headers
    )

    assert lost.json()["Email"]["TrangThai"] is None
    assert mailer.sent == []
    _mode(monkeypatch, "ok")
    checked = await client.post(f"{url}/check", headers=headers)
    assert checked.json()["Email"]["TrangThai"] == "Đã gửi"
    assert len(mailer.sent) == 1


async def test_resending_needs_an_issued_invoice_and_a_valid_address(session, monkeypatch):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"

    before = await client.post(f"{url}/email", json={"Email": "khach@example.com"}, headers=headers)
    invalid = await client.post(url, json={"NguoiMua": {"Email": "khach@"}}, headers=headers)
    two = await client.post(
        url, json={"NguoiMua": {"Email": "khach@example.com,other@example.com"}}, headers=headers
    )

    assert before.status_code == 422
    assert invalid.status_code == 422
    assert two.status_code == 422
    assert await session.scalar(select(func.count()).select_from(ElectronicInvoice)) == 0


class _FakeSmtp:
    instances: ClassVar[list["_FakeSmtp"]] = []

    def __init__(self, host, port, timeout):
        self.calls: list[tuple] = [("connect", host, port, timeout)]
        self.message = None
        _FakeSmtp.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.calls.append(("quit",))

    def starttls(self, context):
        self.calls.append(("starttls",))

    def login(self, username, password):
        self.calls.append(("login", username, password))

    def send_message(self, message):
        self.message = message


def _smtp_settings(monkeypatch, **values):
    # Pinned so a developer's .env cannot change what these tests see.
    defaults = {"SMTP_PORT": "587", "SMTP_SECURITY": "starttls", "SMTP_TIMEOUT_SECONDS": "10"}
    defaults |= {"SMTP_PASSWORD": "", "SMTP_FROM": ""}
    for key, value in (defaults | values).items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


async def test_the_smtp_mailer_logs_in_over_starttls_and_attaches_the_pdf(monkeypatch):
    _FakeSmtp.instances = []
    monkeypatch.setattr(mail_gateway.smtplib, "SMTP", _FakeSmtp)
    _smtp_settings(
        monkeypatch,
        SMTP_HOST="smtp.gmail.com",
        SMTP_USERNAME="nhahang.demo@gmail.com",
        SMTP_PASSWORD="app-password",
    )
    mail = mail_gateway.Mail(
        to="khach@example.com",
        subject="Hóa đơn thử nghiệm C26TSB-00000001 - Nhà hàng",
        body="Kính gửi Quý khách",
        sender_name="Nhà hàng",
        filename="hoa-don-C26TSB-00000001.pdf",
        pdf=b"%PDF-1.4 demo",
    )

    await mail_gateway.SmtpMailer().send(mail)

    (smtp,) = _FakeSmtp.instances
    assert smtp.calls == [
        ("connect", "smtp.gmail.com", 587, 10),
        ("starttls",),
        ("login", "nhahang.demo@gmail.com", "app-password"),
        ("quit",),
    ]
    message = smtp.message
    assert message["To"] == "khach@example.com"
    assert message["Subject"] == mail.subject
    assert "nhahang.demo@gmail.com" in message["From"]
    (attachment,) = list(message.iter_attachments())
    assert attachment.get_filename() == "hoa-don-C26TSB-00000001.pdf"
    assert attachment.get_content() == b"%PDF-1.4 demo"


async def test_the_smtp_mailer_reports_missing_settings_and_refusals(monkeypatch):
    mail = mail_gateway.Mail(
        to="khach@example.com", subject="s", body="b", sender_name="n", filename="f.pdf", pdf=b""
    )
    _smtp_settings(monkeypatch, SMTP_HOST="", SMTP_USERNAME="", SMTP_FROM="")
    with pytest.raises(mail_gateway.MailError, match="Chưa cấu hình"):
        await mail_gateway.SmtpMailer().send(mail)

    class _Refusing(_FakeSmtp):
        def login(self, username, password):
            raise mail_gateway.smtplib.SMTPAuthenticationError(535, b"bad credentials")

    monkeypatch.setattr(mail_gateway.smtplib, "SMTP", _Refusing)
    _smtp_settings(monkeypatch, SMTP_HOST="smtp.gmail.com", SMTP_USERNAME="a@gmail.com")
    with pytest.raises(mail_gateway.MailError, match="App Password"):
        await mail_gateway.SmtpMailer().send(mail)


async def test_a_resend_during_a_send_neither_mails_nor_changes_the_address(session, mailer):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"
    await client.post(url, json={"NguoiMua": {"Email": "khach@example.com"}}, headers=headers)
    record = (await session.execute(select(ElectronicInvoice))).scalar_one()
    record.email_status = "Đang gửi"
    await session.commit()

    busy = await client.post(f"{url}/email", json={"Email": "khac@example.com"}, headers=headers)

    assert busy.json()["Email"]["DiaChi"] == "khach@example.com"
    assert busy.json()["Email"]["TrangThai"] == "Đang gửi"
    assert len(mailer.sent) == 1


async def test_an_invoice_issued_without_email_can_be_mailed_later(session, mailer):
    client = await _client(session)
    headers = await _headers(session)
    order_id, _ = await _paid_order(session, client, headers)
    url = f"/api/v1/sales/orders/{order_id}/e-invoice"
    await client.post(url, json={}, headers=headers)

    mailed = await client.post(f"{url}/email", json={"Email": "khach@example.com"}, headers=headers)

    assert mailed.json()["Email"]["TrangThai"] == "Đã gửi"
    assert [mail.to for mail in mailer.sent] == ["khach@example.com"]
