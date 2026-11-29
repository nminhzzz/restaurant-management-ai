"""Phase 4 Task 2 — line status, cancel, move, cancel order."""

from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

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
from app.modules.settings.models import User
from app.modules.settings.service import seed_reference_data
from app.shared import business_date
from app.shared.audit import SystemAuditLog
from app.shared.enums import VersionStatus
from tests.helpers import ingredient_total, line_status, order_status, table_status


async def _make_client(session):
    async def _get_session():
        yield session

    app.dependency_overrides[get_session] = _get_session
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _headers(session, role="CASHIER", username="tester"):
    await seed_reference_data(session)
    from sqlalchemy import select as sel

    r = await session.execute(sel(User).where(User.username == username))
    u = r.scalar_one_or_none()
    if u is None:
        u = User(
            username=username,
            password_hash=hash_password("pass"),
            full_name=username,
            role_id=role,
            status="Hoạt động",
        )
        session.add(u)
        await session.flush()
        await session.commit()
    tok = create_access_token(str(u.id), {"role": u.role_id, "username": u.username})
    return {"Authorization": f"Bearer {tok}"}, u


async def _setup_dish_with_stock(session, qty=10, need=1, dish_name="Món"):
    g = DishGroup(name="Nhóm", display_order=1, is_deleted=False)
    session.add(g)
    await session.flush()
    d = Dish(name=dish_name, group_id=g.id, is_deleted=False)
    session.add(d)
    await session.flush()
    ing = Ingredient(
        name="NL_" + dish_name, unit="kg", min_stock=1, stock_qty=qty, is_deleted=False
    )
    session.add(ing)
    await session.flush()
    bd = business_date.business_date_of(business_date.now())
    pv = DishPriceVersion(
        dish_id=d.id,
        price=50000,
        business_date=bd,
        status=VersionStatus.HIEU_LUC.value,
        change_type="Tạo mới",
    )
    session.add(pv)
    await session.flush()
    rc = Recipe(
        dish_id=d.id, business_date=bd, status=VersionStatus.HIEU_LUC.value, change_type="Tạo mới"
    )
    session.add(rc)
    await session.flush()
    session.add(RecipeItem(recipe_id=rc.id, ingredient_id=ing.id, quantity=need))
    gr = GoodsReceipt(supplier_id=None, status="Hiệu lực", receipt_date=business_date.now())
    session.add(gr)
    await session.flush()
    gl = GoodsReceiptLine(receipt_id=gr.id, ingredient_id=ing.id, quantity=qty, unit_price=1000)
    session.add(gl)
    await session.flush()
    lot = IngredientLot(
        ingredient_id=ing.id,
        receipt_line_id=gl.id,
        quantity_remaining=qty,
        status="Còn hạn",
        received_at=business_date.now(),
    )
    session.add(lot)
    await session.flush()
    await session.commit()
    return d, ing


async def _table(session, name="Bàn 1"):
    t = DiningTable(name=name, is_deleted=False, status="Trống")
    session.add(t)
    await session.flush()
    await session.commit()
    return t


async def _submit(session, client, headers, dish, table):
    r = await client.post(
        "/api/v1/sales/orders",
        json={"MaBan": table.id, "lines": [{"MaMon": dish.id, "SoLuong": 1}]},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    j = r.json()
    return j["MaOrder"], j["lines"][0]["MaChiTietOrder"]


async def _status(client, headers, order_id, line_id, to):
    return await client.patch(
        f"/api/v1/sales/orders/{order_id}/lines/{line_id}/status", json={"to": to}, headers=headers
    )


@pytest.mark.anyio
async def test_kitchen_moves_a_line_waiting_cooking_done_and_logs_it(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    kitchen, cook = await _headers(session, role="WAREHOUSE", username="bep")
    oid, lid = await _submit(session, client, h, d, t)

    skipped = await _status(client, kitchen, oid, lid, "Hoàn thành")
    assert skipped.status_code == 422
    for to in ("Đang chế biến", "Hoàn thành"):
        r = await _status(client, kitchen, oid, lid, to)
        assert r.status_code == 200, r.text
        assert r.json()["TrangThai"] == to
    assert await line_status(session, lid) == "Hoàn thành"
    back = await _status(client, kitchen, oid, lid, "Chờ làm")
    assert back.status_code == 422

    logs = (
        (
            await session.execute(
                select(SystemAuditLog).where(SystemAuditLog.action == "KITCHEN_LINE_STATUS")
            )
        )
        .scalars()
        .all()
    )
    assert [(log.user_id, log.before, log.after) for log in logs] == [
        (cook.id, {"TrangThai": "Chờ làm"}, {"TrangThai": "Đang chế biến"}),
        (cook.id, {"TrangThai": "Đang chế biến"}, {"TrangThai": "Hoàn thành"}),
    ]


@pytest.mark.anyio
async def test_pressing_the_same_step_again_returns_the_current_status(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    manager, _ = await _headers(session, role="MANAGER", username="ql")
    oid, lid = await _submit(session, client, h, d, t)

    first = await _status(client, manager, oid, lid, "Đang chế biến")
    again = await _status(client, manager, oid, lid, "Đang chế biến")

    assert (first.status_code, again.status_code) == (200, 200)
    assert again.json()["TrangThai"] == "Đang chế biến"
    logs = (
        (
            await session.execute(
                select(SystemAuditLog).where(SystemAuditLog.action == "KITCHEN_LINE_STATUS")
            )
        )
        .scalars()
        .all()
    )
    assert len(logs) == 1


@pytest.mark.anyio
async def test_asking_for_a_status_that_is_not_a_kitchen_step_is_refused(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    kitchen, _ = await _headers(session, role="WAREHOUSE", username="bep")
    oid, lid = await _submit(session, client, h, d, t)

    waiting = await _status(client, kitchen, oid, lid, "Chờ làm")
    await client.post(
        f"/api/v1/sales/orders/{oid}/lines/{lid}/cancel", json={"reason": "x"}, headers=h
    )
    cancelled = await _status(client, kitchen, oid, lid, "Đã hủy")

    assert (waiting.status_code, cancelled.status_code) == (422, 422)


@pytest.mark.anyio
async def test_cashier_cannot_update_kitchen_progress(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    oid, lid = await _submit(session, client, h, d, t)

    r = await _status(client, h, oid, lid, "Đang chế biến")

    assert r.status_code == 403
    assert await line_status(session, lid) == "Chờ làm"


@pytest.mark.anyio
async def test_a_line_of_another_order_or_a_cancelled_line_is_refused(session):
    d, ing = await _setup_dish_with_stock(session)
    t1 = await _table(session, "Bàn 1")
    t2 = await _table(session, "Bàn 2")
    client = await _make_client(session)
    h, _ = await _headers(session)
    kitchen, _ = await _headers(session, role="WAREHOUSE", username="bep")
    oid1, lid1 = await _submit(session, client, h, d, t1)
    oid2, lid2 = await _submit(session, client, h, d, t2)
    cancelled = await client.post(
        f"/api/v1/sales/orders/{oid2}/lines/{lid2}/cancel", json={"reason": "đổi ý"}, headers=h
    )
    assert cancelled.status_code == 200

    wrong_order = await _status(client, kitchen, oid2, lid1, "Đang chế biến")
    on_cancelled = await _status(client, kitchen, oid2, lid2, "Đang chế biến")

    assert (wrong_order.status_code, on_cancelled.status_code) == (404, 422)
    assert await line_status(session, lid1) == "Chờ làm"


@pytest.mark.anyio
async def test_old_finished_statuses_have_no_next_step(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    kitchen, _ = await _headers(session, role="WAREHOUSE", username="bep")
    oid, lid = await _submit(session, client, h, d, t)
    await session.execute(
        text("UPDATE CHI_TIET_ORDER SET TrangThai='Đã phục vụ' WHERE MaChiTietOrder=:id"),
        {"id": lid},
    )
    await session.commit()

    for to in ("Đang chế biến", "Hoàn thành"):
        r = await _status(client, kitchen, oid, lid, to)
        assert r.status_code == 422
    queue = await client.get("/api/v1/sales/kitchen", headers=kitchen)
    assert queue.json()["items"] == []


@pytest.mark.anyio
async def test_waiting_line_cancel_returns_stock(session):
    d, ing = await _setup_dish_with_stock(session, qty=10)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    oid, lid = await _submit(session, client, h, d, t)
    before = await ingredient_total(session, d)
    r = await client.post(
        f"/api/v1/sales/orders/{oid}/lines/{lid}/cancel", json={"reason": "khách đổi ý"}, headers=h
    )
    assert r.status_code == 200
    after = await ingredient_total(session, d)
    assert after == before + 1


@pytest.mark.anyio
async def test_cancelling_a_line_through_another_order_changes_nothing(session):
    d, ing = await _setup_dish_with_stock(session, qty=10)
    t1 = await _table(session, "Bàn 1")
    t2 = await _table(session, "Bàn 2")
    client = await _make_client(session)
    h, _ = await _headers(session)
    oid1, lid1 = await _submit(session, client, h, d, t1)
    oid2, _ = await _submit(session, client, h, d, t2)
    before = await ingredient_total(session, d)

    r = await client.post(
        f"/api/v1/sales/orders/{oid2}/lines/{lid1}/cancel", json={"reason": "nhầm"}, headers=h
    )

    assert r.status_code == 404
    assert await line_status(session, lid1) == "Chờ làm"
    assert await ingredient_total(session, d) == before


@pytest.mark.anyio
async def test_confirmed_line_cannot_cancel(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    oid, lid = await _submit(session, client, h, d, t)
    kitchen, _ = await _headers(session, role="WAREHOUSE", username="bep")
    started = await _status(client, kitchen, oid, lid, "Đang chế biến")
    assert started.status_code == 200
    r = await client.post(
        f"/api/v1/sales/orders/{oid}/lines/{lid}/cancel", json={"reason": "x"}, headers=h
    )
    assert r.status_code == 422


@pytest.mark.anyio
async def test_move_table(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session, "Bàn A")
    t2 = await _table(session, "Bàn B")
    client = await _make_client(session)
    h, _ = await _headers(session)
    oid, _ = await _submit(session, client, h, d, t)
    r = await client.post(f"/api/v1/sales/orders/{oid}/move", json={"MaBanDich": t2.id}, headers=h)
    assert r.status_code == 200
    assert r.json()["MaBan"] == t2.id
    assert await table_status(session, t.id) == "Trống"
    assert await table_status(session, t2.id) == "Đang phục vụ"


@pytest.mark.anyio
async def test_move_to_occupied_refused(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session, "A")
    t2 = DiningTable(name="B", is_deleted=False, status="Đang phục vụ")
    session.add(t2)
    await session.flush()
    await session.commit()
    client = await _make_client(session)
    h, _ = await _headers(session)
    oid, _ = await _submit(session, client, h, d, t)
    r = await client.post(f"/api/v1/sales/orders/{oid}/move", json={"MaBanDich": t2.id}, headers=h)
    assert r.status_code == 422


@pytest.mark.anyio
async def test_only_manager_cancel_whole(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session)
    client = await _make_client(session)
    h_cash, _ = await _headers(session, role="CASHIER", username="cashier01")
    h_mgr, _ = await _headers(session, role="MANAGER", username="manager01")
    oid, _ = await _submit(session, client, h_cash, d, t)
    r = await client.post(
        f"/api/v1/sales/orders/{oid}/cancel", json={"reason": "x"}, headers=h_cash
    )
    assert r.status_code == 403
    r = await client.post(
        f"/api/v1/sales/orders/{oid}/cancel", json={"reason": "khách bỏ về"}, headers=h_mgr
    )
    assert r.status_code == 200
    assert await order_status(session, oid) == "Đã hủy"


@pytest.mark.anyio
async def test_cancel_whole_requires_reason(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session, role="MANAGER", username="mgr2")
    oid, _ = await _submit(session, client, h, d, t)
    r = await client.post(f"/api/v1/sales/orders/{oid}/cancel", json={"reason": ""}, headers=h)
    assert r.status_code == 422


@pytest.mark.anyio
async def test_cancel_order_refused_while_qr_pending(session):
    """FR-SALE-25: a live QR transaction must be cancelled/expired before the order can be."""
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session)
    client = await _make_client(session)
    h_mgr, _ = await _headers(session, role="MANAGER", username="mgr3")
    oid, _ = await _submit(session, client, h_mgr, d, t)
    await client.post(f"/api/v1/sales/orders/{oid}/pay/qr", headers=h_mgr)

    r = await client.post(
        f"/api/v1/sales/orders/{oid}/cancel", json={"reason": "khách đổi ý"}, headers=h_mgr
    )
    assert r.status_code == 422
    assert await order_status(session, oid) == "Chờ xác nhận thanh toán"


@pytest.mark.anyio
async def test_cancel_order_allowed_after_qr_expired(session, monkeypatch):
    """FR-SALE-25: once the QR has expired, cancelling the order is allowed again."""
    from datetime import datetime, timedelta

    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session)
    client = await _make_client(session)
    h_mgr, _ = await _headers(session, role="MANAGER", username="mgr4")
    oid, _ = await _submit(session, client, h_mgr, d, t)
    r = await client.post(f"/api/v1/sales/orders/{oid}/pay/qr", headers=h_mgr)
    created = datetime.fromisoformat(r.json()["ThoiDiemTaoQR"])
    monkeypatch.setattr(business_date, "now", lambda: created + timedelta(minutes=11))

    r2 = await client.post(
        f"/api/v1/sales/orders/{oid}/cancel", json={"reason": "khách đổi ý"}, headers=h_mgr
    )
    assert r2.status_code == 200
    assert await order_status(session, oid) == "Đã hủy"


@pytest.mark.anyio
async def test_cancel_order_allowed_after_qr_cancelled(session):
    """FR-SALE-25/29: cancelling the QR first frees the order to be cancelled too."""
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session)
    client = await _make_client(session)
    h_mgr, _ = await _headers(session, role="MANAGER", username="mgr5")
    oid, _ = await _submit(session, client, h_mgr, d, t)
    r = await client.post(f"/api/v1/sales/orders/{oid}/pay/qr", headers=h_mgr)
    pid = r.json()["MaGiaoDich"]
    await client.post(f"/api/v1/sales/payments/{pid}/cancel", headers=h_mgr)

    r2 = await client.post(
        f"/api/v1/sales/orders/{oid}/cancel", json={"reason": "khách đổi ý"}, headers=h_mgr
    )
    assert r2.status_code == 200
    assert await order_status(session, oid) == "Đã hủy"


@pytest.mark.anyio
async def test_cancelling_last_live_line_keeps_order_open(session):
    """Cancelling every sent line leaves the order open for another round (FR-SALE-10)."""
    d, ing = await _setup_dish_with_stock(session, qty=10)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    oid, lid = await _submit(session, client, h, d, t)
    before = await ingredient_total(session, d)

    r = await client.post(
        f"/api/v1/sales/orders/{oid}/lines/{lid}/cancel", json={"reason": "khách đổi ý"}, headers=h
    )
    assert r.status_code == 200
    assert await ingredient_total(session, d) == before + 1
    assert await order_status(session, oid) == "Đang mở"
    # Cancelling lines does not prove the guests left; release is explicit (FR-CAT-18).
    assert await table_status(session, t.id) == "Đang phục vụ"

    more = await client.post(
        f"/api/v1/sales/orders/{oid}/lines",
        json={"dish_id": d.id, "quantity": 1},
        headers=h,
    )
    assert more.status_code == 201, more.text
    assert await order_status(session, oid) == "Đang mở"


@pytest.mark.anyio
async def test_reducing_then_cancelling_returns_exactly_what_was_drawn(session):
    """FR-SALE-08/11: the reduce and the cancel together return the line's charge, no more."""
    d, ing = await _setup_dish_with_stock(session, qty=10)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    created = await client.post(
        "/api/v1/sales/orders",
        json={"MaBan": t.id, "lines": [{"MaMon": d.id, "SoLuong": 3}]},
        headers=h,
    )
    assert created.status_code == 201
    oid, lid = created.json()["MaOrder"], created.json()["lines"][0]["MaChiTietOrder"]
    assert await ingredient_total(session, d) == 7
    await client.patch(
        f"/api/v1/sales/orders/{oid}/lines/{lid}",
        json={"SoLuong": 1, "LyDo": "khách bớt món"},
        headers=h,
    )
    assert await ingredient_total(session, d) == 9

    r = await client.post(
        f"/api/v1/sales/orders/{oid}/lines/{lid}/cancel", json={"reason": "khách đổi ý"}, headers=h
    )
    assert r.status_code == 200
    assert await ingredient_total(session, d) == 10


@pytest.mark.anyio
async def test_increase_creates_current_snapshot_line_and_ticket_once(session):
    from sqlalchemy import func, select

    from app.modules.sales.models import KitchenTicket, OrderLine

    dish, ing = await _setup_dish_with_stock(session, qty=20)
    table = await _table(session)
    client = await _make_client(session)
    headers, _ = await _headers(session)
    oid, lid = await _submit(session, client, headers, dish, table)
    old = await session.get(OrderLine, lid)
    old_price_id, old_recipe_id = old.price_version_id, old.recipe_id
    old_price = await session.get(DishPriceVersion, old_price_id)
    old_recipe = await session.get(Recipe, old_recipe_id)
    old_price.status = "Hết hiệu lực"
    old_recipe.status = "Hết hiệu lực"
    bd = business_date.business_date_of(business_date.now())
    price = DishPriceVersion(
        dish_id=dish.id,
        price=70000,
        business_date=bd,
        status="Đang áp dụng",
        change_type="Cập nhật",
    )
    recipe = Recipe(
        dish_id=dish.id, business_date=bd, status="Đang áp dụng", change_type="Cập nhật"
    )
    session.add_all([price, recipe])
    await session.flush()
    session.add(RecipeItem(recipe_id=recipe.id, ingredient_id=ing.id, quantity=2))
    await session.commit()
    payload = {"quantity": 3, "request_line_id": "increase-once"}
    first = await client.patch(
        f"/api/v1/sales/orders/{oid}/lines/{lid}", json=payload, headers=headers
    )
    assert first.status_code == 200, first.text
    added_id = first.json()["MaChiTietOrder"]
    assert added_id != lid
    added = await session.get(OrderLine, added_id)
    await session.refresh(old)
    await session.refresh(ing)
    assert (old.quantity, old.price_version_id, old.recipe_id) == (1, old_price_id, old_recipe_id)
    assert (added.quantity, added.price_version_id, added.recipe_id, added.unit_price) == (
        2,
        price.id,
        recipe.id,
        70000,
    )
    assert ing.stock_qty == 15
    second = await client.patch(
        f"/api/v1/sales/orders/{oid}/lines/{lid}", json=payload, headers=headers
    )
    assert second.status_code == 200, second.text
    assert second.json()["MaChiTietOrder"] == added_id
    assert (
        await session.execute(
            select(func.count()).select_from(KitchenTicket).where(KitchenTicket.order_id == oid)
        )
    ).scalar_one() == 2
    assert (
        await session.execute(
            select(func.count()).select_from(OrderLine).where(OrderLine.order_id == oid)
        )
    ).scalar_one() == 2


@pytest.mark.anyio
async def test_increase_without_idempotency_key_directs_to_add_flow(session):
    dish, _ = await _setup_dish_with_stock(session)
    table = await _table(session)
    client = await _make_client(session)
    headers, _ = await _headers(session)
    oid, lid = await _submit(session, client, headers, dish, table)
    result = await client.patch(
        f"/api/v1/sales/orders/{oid}/lines/{lid}", json={"quantity": 2}, headers=headers
    )
    assert result.status_code == 422
    assert "gọi thêm" in result.text.lower()


@pytest.mark.anyio
async def test_reducing_a_line_is_recorded_in_the_audit_log(session):
    """FR-SALE-10: a reduction is a partial cancel, so who/when/how many must be traceable."""
    d, _ = await _setup_dish_with_stock(session, qty=10)
    t = await _table(session)
    client = await _make_client(session)
    h, actor = await _headers(session)
    created = await client.post(
        "/api/v1/sales/orders",
        json={"MaBan": t.id, "lines": [{"MaMon": d.id, "SoLuong": 3}]},
        headers=h,
    )
    oid, lid = created.json()["MaOrder"], created.json()["lines"][0]["MaChiTietOrder"]

    without_reason = await client.patch(
        f"/api/v1/sales/orders/{oid}/lines/{lid}", json={"SoLuong": 1}, headers=h
    )
    reduced = await client.patch(
        f"/api/v1/sales/orders/{oid}/lines/{lid}",
        json={"SoLuong": 1, "LyDo": "khách bớt món"},
        headers=h,
    )

    # TC-SALE-32: no reduction, and no audit row, without a stated reason.
    assert without_reason.status_code == 422
    assert reduced.status_code == 200
    rows = (
        (
            await session.execute(
                select(SystemAuditLog).where(
                    SystemAuditLog.action == "REDUCE_ORDER_LINE",
                    SystemAuditLog.target_id == str(lid),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert rows[0].user_id == actor.id
    assert rows[0].before == {"SoLuong": 3}
    assert rows[0].reason == "khách bớt món"
    assert rows[0].after == {"SoLuong": 1}


@pytest.mark.anyio
async def test_patching_the_same_quantity_writes_no_audit_row(session):
    d, _ = await _setup_dish_with_stock(session, qty=10)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    created = await client.post(
        "/api/v1/sales/orders",
        json={"MaBan": t.id, "lines": [{"MaMon": d.id, "SoLuong": 2}]},
        headers=h,
    )
    oid, lid = created.json()["MaOrder"], created.json()["lines"][0]["MaChiTietOrder"]

    await client.patch(f"/api/v1/sales/orders/{oid}/lines/{lid}", json={"SoLuong": 2}, headers=h)

    count = (
        (
            await session.execute(
                select(SystemAuditLog).where(SystemAuditLog.action == "REDUCE_ORDER_LINE")
            )
        )
        .scalars()
        .all()
    )
    assert count == []


async def _dish_without_stock(session, need):
    """A sellable dish whose only ingredient has never been received."""
    group = DishGroup(name="Nhóm giá vốn", display_order=1, is_deleted=False)
    session.add(group)
    await session.flush()
    dish = Dish(name="Món giá vốn", group_id=group.id, is_deleted=False)
    ingredient = Ingredient(
        name="NL giá vốn", unit="kg", min_stock=1, stock_qty=0, is_deleted=False
    )
    session.add_all([dish, ingredient])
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
                price=50000,
                business_date=bd,
                status=VersionStatus.HIEU_LUC.value,
                change_type="Tạo mới",
            ),
            recipe,
        ]
    )
    await session.flush()
    session.add(RecipeItem(recipe_id=recipe.id, ingredient_id=ingredient.id, quantity=need))
    await session.commit()
    return dish, ingredient.id


async def _receive(session, client, ingredient_id, quantity, unit_price):
    manager, _ = await _headers(session, role="MANAGER", username="manager_cost")
    r = await client.post(
        "/api/v1/inventory/receipts",
        json={
            "lines": [
                {"ingredient_id": ingredient_id, "quantity": quantity, "unit_price": unit_price}
            ]
        },
        headers=manager,
    )
    assert r.status_code == 201, r.text


async def _ledger(session, ingredient_id):
    from app.modules.inventory.models import StockMovement

    rows = await session.execute(
        select(StockMovement.kind, StockMovement.qty, StockMovement.value)
        .where(StockMovement.ingredient_id == ingredient_id)
        .order_by(StockMovement.id)
    )
    return [tuple(row) for row in rows]


async def _cost_rows(session, ingredient_id):
    from app.modules.inventory.models import AverageCostHistory

    rows = await session.execute(
        select(AverageCostHistory.avg_cost, AverageCostHistory.stock_qty)
        .where(AverageCostHistory.ingredient_id == ingredient_id)
        .order_by(AverageCostHistory.effective_at)
    )
    return [tuple(row) for row in rows]


@pytest.mark.anyio
async def test_a_sent_dish_is_valued_at_the_unit_cost_in_force_and_keeps_that_value(session):
    """FR-INV-03: the draw is valued once; a later receipt does not reprice it."""
    d, iid = await _dish_without_stock(session, need=20)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    await _receive(session, client, iid, 100, 12_000)

    await _submit(session, client, h, d, t)
    await _receive(session, client, iid, 70, 18_428.57)

    assert (await _ledger(session, iid))[1] == ("Trừ tự động", -20, -240_000)
    # (80 x 12.000 + 70 x 18.428,57) / 150
    assert (await _cost_rows(session, iid))[-1] == (15_000, 150)


@pytest.mark.anyio
async def test_a_cancelled_waiting_dish_returns_at_the_unit_cost_it_left_with(session):
    """TC-BR-24: (150 x 15.000 + 20 x 12.000) / 170 = 14.647,06 and one new history row."""
    d, iid = await _dish_without_stock(session, need=20)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    await _receive(session, client, iid, 100, 12_000)
    oid, lid = await _submit(session, client, h, d, t)
    await _receive(session, client, iid, 70, 18_428.57)
    rows_before = len(await _cost_rows(session, iid))

    r = await client.post(
        f"/api/v1/sales/orders/{oid}/lines/{lid}/cancel", json={"reason": "khách đổi ý"}, headers=h
    )

    assert r.status_code == 200, r.text
    assert (await _ledger(session, iid))[-1] == ("Hoàn kho", 20, 240_000)
    history = await _cost_rows(session, iid)
    assert len(history) == rows_before + 1
    assert history[-1] == (Decimal("14647.06"), 170)


@pytest.mark.anyio
async def test_a_dish_sent_before_any_receipt_is_priced_by_the_first_one(session):
    """TC-BR-25: unknown until the first valid receipt, then priced once at its unit price."""
    d, ing = await _setup_dish_with_stock(session, qty=5, need=1)
    iid = ing.id
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)

    await _submit(session, client, h, d, t)
    assert await _ledger(session, iid) == [("Trừ tự động", -1, None)]
    await _receive(session, client, iid, 5, 6)

    assert await _ledger(session, iid) == [("Trừ tự động", -1, -6), ("Nhập", 5, 30)]
    assert await _cost_rows(session, iid) == [(6, 9)]


@pytest.mark.anyio
async def test_an_old_order_still_names_a_dish_that_was_deleted_since(session):
    """TC-CAT-10: the order detail showed 'Món #13' once the dish was soft-deleted."""
    d, _ = await _setup_dish_with_stock(session, qty=5, dish_name="Ốc xào")
    dish_id = d.id
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    oid, _ = await _submit(session, client, h, d, t)
    manager, _ = await _headers(session, role="MANAGER", username="manager_delete")
    deleted = await client.delete(f"/api/v1/catalog/dishes/{dish_id}", headers=manager)
    assert deleted.status_code == 204, deleted.text

    detail = await client.get(f"/api/v1/sales/orders/{oid}", headers=h)

    assert detail.status_code == 200, detail.text
    assert [line["TenMon"] for line in detail.json()["lines"]] == ["Ốc xào"]


@pytest.mark.anyio
async def test_released_open_order_can_be_reseated_and_grow_again(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session, "Bàn A")
    client = await _make_client(session)
    h, _ = await _headers(session)
    oid, _ = await _submit(session, client, h, d, t)
    released = await client.post(
        f"/api/v1/sales/tables/{t.id}/release", json={"order_id": oid}, headers=h
    )
    assert released.status_code == 200, released.text
    blocked = await client.post(
        f"/api/v1/sales/orders/{oid}/lines", json={"MaMon": d.id, "SoLuong": 1}, headers=h
    )
    assert blocked.status_code == 422

    r = await client.post(f"/api/v1/sales/orders/{oid}/move", json={"MaBanDich": t.id}, headers=h)
    assert r.status_code == 200, r.text
    assert await table_status(session, t.id) == "Đang phục vụ"
    again = await client.post(
        f"/api/v1/sales/orders/{oid}/lines", json={"MaMon": d.id, "SoLuong": 1}, headers=h
    )
    assert again.status_code in (200, 201), again.text


@pytest.mark.anyio
async def test_reseating_leaves_the_old_table_with_its_new_party(session):
    d, ing = await _setup_dish_with_stock(session)
    t = await _table(session, "Bàn A")
    t2 = await _table(session, "Bàn B")
    client = await _make_client(session)
    h, _ = await _headers(session)
    first, _ = await _submit(session, client, h, d, t)
    released = await client.post(
        f"/api/v1/sales/tables/{t.id}/release", json={"order_id": first}, headers=h
    )
    assert released.status_code == 200, released.text
    second, _ = await _submit(session, client, h, d, t)

    taken = await client.post(
        f"/api/v1/sales/orders/{first}/move", json={"MaBanDich": t.id}, headers=h
    )
    assert taken.status_code == 422
    r = await client.post(
        f"/api/v1/sales/orders/{first}/move", json={"MaBanDich": t2.id}, headers=h
    )
    assert r.status_code == 200, r.text

    rows = (
        await session.execute(
            select(DiningTable.id, DiningTable.status, DiningTable.current_order_id)
            .where(DiningTable.id.in_([t.id, t2.id]))
            .execution_options(populate_existing=True)
        )
    ).all()
    state = {row.id: (row.status, row.current_order_id) for row in rows}
    assert state[t.id] == ("Đang phục vụ", second)
    assert state[t2.id] == ("Đang phục vụ", first)


@pytest.mark.anyio
async def test_kitchen_queue_lists_sent_orders_oldest_first_without_the_cart(session):
    d, ing = await _setup_dish_with_stock(session, qty=10)
    t1 = await _table(session, "Bàn 1")
    t2 = await _table(session, "Bàn 2")
    t3 = await _table(session, "Bàn 3")
    client = await _make_client(session)
    h, _ = await _headers(session)
    kitchen, _ = await _headers(session, role="WAREHOUSE", username="bep")
    oid1, lid1 = await _submit(session, client, h, d, t1)
    oid2, lid2 = await _submit(session, client, h, d, t2)
    held = await client.post(
        "/api/v1/sales/holds", json={"table_id": t3.id, "dish_id": d.id, "quantity": 1}, headers=h
    )
    assert held.status_code == 201, held.text

    queue = await client.get("/api/v1/sales/kitchen", headers=kitchen)

    assert queue.status_code == 200
    items = queue.json()["items"]
    assert [(o["MaOrder"], o["TenBan"]) for o in items] == [(oid1, "Bàn 1"), (oid2, "Bàn 2")]
    assert items[0]["lines"][0] | {"ThoiDiemGui": None} == {
        "MaChiTietOrder": lid1,
        "MaMon": d.id,
        "TenMon": "Món",
        "SoLuong": 1,
        "GhiChu": None,
        "ThoiDiemGui": None,
        "TrangThai": "Chờ làm",
    }
    assert items[0]["MaOrderHienThi"]

    for to in ("Đang chế biến", "Hoàn thành"):
        await _status(client, kitchen, oid1, lid1, to)
    after = (await client.get("/api/v1/sales/kitchen", headers=kitchen)).json()["items"]
    assert [o["MaOrder"] for o in after] == [oid2]
    cashier = await client.get("/api/v1/sales/kitchen", headers=h)
    assert cashier.status_code == 403


@pytest.mark.anyio
async def test_kitchen_queue_keeps_finished_and_cancelled_lines_of_a_pending_order(session):
    d, ing = await _setup_dish_with_stock(session, qty=10)
    t = await _table(session)
    client = await _make_client(session)
    h, _ = await _headers(session)
    kitchen, _ = await _headers(session, role="WAREHOUSE", username="bep")
    r = await client.post(
        "/api/v1/sales/orders",
        json={
            "MaBan": t.id,
            "lines": [
                {"MaMon": d.id, "SoLuong": 1},
                {"MaMon": d.id, "SoLuong": 3, "GhiChu": "ít cay"},
                {"MaMon": d.id, "SoLuong": 1},
            ],
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    oid = r.json()["MaOrder"]
    done, pending, dropped = (line["MaChiTietOrder"] for line in r.json()["lines"])
    for to in ("Đang chế biến", "Hoàn thành"):
        await _status(client, kitchen, oid, done, to)
    await client.post(
        f"/api/v1/sales/orders/{oid}/lines/{dropped}/cancel", json={"reason": "x"}, headers=h
    )

    items = (await client.get("/api/v1/sales/kitchen", headers=kitchen)).json()["items"]

    assert [
        (line["MaChiTietOrder"], line["SoLuong"], line["GhiChu"], line["TrangThai"])
        for line in items[0]["lines"]
    ] == [
        (done, 1, None, "Hoàn thành"),
        (pending, 3, "ít cay", "Chờ làm"),
        (dropped, 1, None, "Đã hủy"),
    ]
