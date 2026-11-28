"""Electronic invoice after payment (handoff 2026-11-28, bổ sung nghiệp vụ)."""

from datetime import timedelta
from decimal import Decimal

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
