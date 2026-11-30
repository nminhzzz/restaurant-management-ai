"""Handoff 2026-11-29: a new order for guests who stay seated after paying."""

import pytest
from sqlalchemy import func, select

from app.modules.catalog.models import DiningTable
from app.modules.inventory.models import StockMovement
from app.modules.sales.models import Order, Reservation
from tests.modules.test_sales_line_lifecycle import (
    _headers,
    _make_client,
    _setup_dish_with_stock,
    _submit,
    _table,
)

pytestmark = pytest.mark.anyio


async def _paid_table(session, client, headers, dish, table):
    order_id, _ = await _submit(session, client, headers, dish, table)
    paid = await client.post(f"/api/v1/sales/orders/{order_id}/pay/cash", headers=headers)
    assert paid.status_code == 200, paid.text
    return order_id


async def _hold(client, headers, dish, table, paid_order_id, quantity=2):
    return await client.post(
        "/api/v1/sales/holds",
        json={
            "table_id": table.id,
            "paid_order_id": paid_order_id,
            "dish_id": dish.id,
            "quantity": quantity,
        },
        headers=headers,
    )


async def _send(client, headers, dish, table, paid_order_id, hold_id, quantity=2, request="r1"):
    return await client.post(
        "/api/v1/sales/orders",
        json={
            "MaBan": table.id,
            "MaOrderDaThanhToan": paid_order_id,
            "request_id": request,
            "lines": [{"MaMon": dish.id, "SoLuong": quantity, "hold_id": hold_id}],
        },
        headers=headers,
    )


async def _seated(session, table_id):
    table = (
        await session.execute(
            select(DiningTable)
            .where(DiningTable.id == table_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return table.status, table.current_order_id


async def _count(session, model):
    return await session.scalar(select(func.count()).select_from(model))


async def test_adding_after_payment_opens_a_new_order_with_its_own_invoice(session):
    dish, _ = await _setup_dish_with_stock(session, qty=10)
    table = await _table(session)
    client = await _make_client(session)
    headers, _ = await _headers(session)
    paid_id = await _paid_table(session, client, headers, dish, table)

    hold = await _hold(client, headers, dish, table, paid_id)
    assert hold.status_code == 201, hold.text
    assert await _seated(session, table.id) == ("Đang phục vụ", paid_id)
    sent = await _send(client, headers, dish, table, paid_id, hold.json()["MaGiuCho"])
    assert sent.status_code == 201, sent.text
    new_id = sent.json()["MaOrder"]
    movements = await _count(session, StockMovement)
    again = await _send(client, headers, dish, table, paid_id, hold.json()["MaGiuCho"])

    assert again.json()["MaOrder"] == new_id
    assert new_id != paid_id
    assert await _count(session, Order) == 2
    assert await _count(session, StockMovement) == movements
    assert await _seated(session, table.id) == ("Đang phục vụ", new_id)
    kitchen, _ = await _headers(session, role="WAREHOUSE", username="bep")
    queue = (await client.get("/api/v1/sales/kitchen", headers=kitchen)).json()["items"]
    assert [o["MaOrder"] for o in queue] == [paid_id, new_id]

    paid_new = await client.post(f"/api/v1/sales/orders/{new_id}/pay/cash", headers=headers)
    assert paid_new.status_code == 200, paid_new.text
    first = (await client.get(f"/api/v1/sales/orders/{paid_id}/invoice", headers=headers)).json()
    second = (await client.get(f"/api/v1/sales/orders/{new_id}/invoice", headers=headers)).json()
    assert (first["TongTien"], second["TongTien"]) == (50000, 100000)
    assert first["SoHoaDon"] != second["SoHoaDon"]
    old = (await client.get(f"/api/v1/sales/orders/{paid_id}", headers=headers)).json()
    assert [line["SoLuong"] for line in old["lines"]] == [1]


async def test_a_paid_table_still_refuses_a_plain_new_order(session):
    dish, _ = await _setup_dish_with_stock(session, qty=10)
    table = await _table(session)
    client = await _make_client(session)
    headers, _ = await _headers(session)
    await _paid_table(session, client, headers, dish, table)

    hold = await _hold(client, headers, dish, table, None)

    assert hold.status_code == 422


async def test_dropping_the_cart_keeps_the_table_on_the_paid_order(session):
    dish, _ = await _setup_dish_with_stock(session, qty=10)
    table = await _table(session)
    client = await _make_client(session)
    headers, _ = await _headers(session)
    paid_id = await _paid_table(session, client, headers, dish, table)
    hold = await _hold(client, headers, dish, table, paid_id)

    dropped = await client.delete(f"/api/v1/sales/holds/{hold.json()['MaGiuCho']}", headers=headers)

    assert dropped.status_code == 200
    assert await _count(session, Order) == 1
    assert await _seated(session, table.id) == ("Đang phục vụ", paid_id)


async def test_a_released_table_refuses_adding_after_the_old_paid_order(session):
    dish, _ = await _setup_dish_with_stock(session, qty=10)
    table = await _table(session)
    client = await _make_client(session)
    headers, _ = await _headers(session)
    paid_id = await _paid_table(session, client, headers, dish, table)
    hold = await _hold(client, headers, dish, table, paid_id)
    released = await client.post(
        f"/api/v1/sales/tables/{table.id}/release", json={"order_id": paid_id}, headers=headers
    )
    assert released.status_code == 200, released.text

    late_hold = await _hold(client, headers, dish, table, paid_id)
    late_send = await _send(client, headers, dish, table, paid_id, hold.json()["MaGiuCho"])

    assert (late_hold.status_code, late_send.status_code) == (422, 422)
    assert "tải lại" in late_hold.json()["error"]["message"]
    assert await _count(session, Order) == 1


async def test_only_one_of_two_carts_from_the_same_paid_order_is_sent(session):
    dish, _ = await _setup_dish_with_stock(session, qty=10)
    table = await _table(session)
    client = await _make_client(session)
    headers, _ = await _headers(session)
    other, _ = await _headers(session, username="thungan2")
    paid_id = await _paid_table(session, client, headers, dish, table)
    first = await _hold(client, headers, dish, table, paid_id, quantity=1)
    second = await _hold(client, other, dish, table, paid_id, quantity=1)

    sent = await _send(client, headers, dish, table, paid_id, first.json()["MaGiuCho"], 1, "a")
    movements = await _count(session, StockMovement)
    late = await _send(client, other, dish, table, paid_id, second.json()["MaGiuCho"], 1, "b")

    assert (sent.status_code, late.status_code) == (201, 422)
    assert await _count(session, Order) == 2
    assert await _count(session, StockMovement) == movements
    new_id = sent.json()["MaOrder"]
    assert await _seated(session, table.id) == ("Đang phục vụ", new_id)
    stale_release = await client.post(
        f"/api/v1/sales/tables/{table.id}/release", json={"order_id": paid_id}, headers=headers
    )
    assert stale_release.status_code == 422
    assert await _seated(session, table.id) == ("Đang phục vụ", new_id)


async def test_an_unpaid_order_cannot_be_followed_by_a_new_one(session):
    dish, _ = await _setup_dish_with_stock(session, qty=10)
    table = await _table(session)
    client = await _make_client(session)
    headers, _ = await _headers(session)
    open_id, _ = await _submit(session, client, headers, dish, table)

    hold = await _hold(client, headers, dish, table, open_id)

    assert hold.status_code == 422


async def test_a_send_without_a_client_hold_can_follow_a_paid_order(session):
    dish, _ = await _setup_dish_with_stock(session, qty=10)
    table = await _table(session)
    client = await _make_client(session)
    headers, _ = await _headers(session)
    paid_id = await _paid_table(session, client, headers, dish, table)

    sent = await client.post(
        "/api/v1/sales/orders",
        json={
            "MaBan": table.id,
            "MaOrderDaThanhToan": paid_id,
            "lines": [{"MaMon": dish.id, "SoLuong": 1}],
        },
        headers=headers,
    )

    assert sent.status_code == 201, sent.text
    assert await _seated(session, table.id) == ("Đang phục vụ", sent.json()["MaOrder"])


async def test_releasing_the_table_drops_a_cart_opened_after_payment(session):
    dish, _ = await _setup_dish_with_stock(session, qty=10)
    table = await _table(session)
    client = await _make_client(session)
    headers, _ = await _headers(session)
    paid_id = await _paid_table(session, client, headers, dish, table)
    hold = await _hold(client, headers, dish, table, paid_id)
    hold_id = hold.json()["MaGiuCho"]

    released = await client.post(
        f"/api/v1/sales/tables/{table.id}/release", json={"order_id": paid_id}, headers=headers
    )

    assert released.status_code == 200, released.text
    held = (
        await session.execute(
            select(Reservation)
            .where(Reservation.id == hold_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert held.status != "Đang giữ"
