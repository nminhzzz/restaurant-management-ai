"""Stored dish portions for the order screen (handoff 2026-11-28, việc 1)."""

from contextlib import asynccontextmanager
from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.database import get_session
from app.core.security import create_access_token, hash_password
from app.main import app
from app.modules.catalog.models import (
    DiningTable,
    Dish,
    DishGroup,
    DishPortion,
    DishPriceVersion,
    Ingredient,
    Recipe,
    RecipeItem,
)
from app.modules.inventory.models import GoodsReceipt, GoodsReceiptLine, IngredientLot
from app.modules.sales import portions
from app.modules.sales.models import Reservation
from app.modules.settings.models import User
from app.modules.settings.service import seed_reference_data
from app.shared import business_date
from app.shared.enums import VersionStatus

pytestmark = pytest.mark.anyio


def _same_session(session):
    """A session factory for the worker functions that reuses the test's one connection."""

    @asynccontextmanager
    async def _factory():
        yield session

    return _factory


async def _client(session):
    async def _get_session():
        yield session

    app.dependency_overrides[get_session] = _get_session
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _headers(session):
    await seed_reference_data(session)
    user = User(
        username="cashier_portions",
        password_hash=hash_password("pass"),
        full_name="Cashier",
        role_id="CASHIER",
        status="Hoạt động",
    )
    session.add(user)
    await session.commit()
    token = create_access_token(str(user.id), {"role": "CASHIER", "username": user.username})
    return {"Authorization": f"Bearer {token}"}


async def _ingredient(session, name, grams):
    ingredient = Ingredient(name=name, unit="g", min_stock=0, stock_qty=grams, is_deleted=False)
    session.add(ingredient)
    await session.flush()
    receipt = GoodsReceipt(supplier_id=None, status="Hiệu lực", receipt_date=business_date.now())
    session.add(receipt)
    await session.flush()
    line = GoodsReceiptLine(
        receipt_id=receipt.id, ingredient_id=ingredient.id, quantity=grams, unit_price=100
    )
    session.add(line)
    await session.flush()
    session.add(
        IngredientLot(
            ingredient_id=ingredient.id,
            receipt_line_id=line.id,
            quantity_remaining=grams,
            status="Còn hạn",
            received_at=business_date.now(),
        )
    )
    await session.flush()
    return ingredient


async def _dish(session, group, name, uses):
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
                price=80000,
                business_date=bd,
                status=VersionStatus.HIEU_LUC.value,
                change_type="Tạo mới",
            ),
            recipe,
        ]
    )
    await session.flush()
    for ingredient, grams in uses:
        session.add(RecipeItem(recipe_id=recipe.id, ingredient_id=ingredient.id, quantity=grams))
    await session.flush()
    return dish


async def _chicken_menu(session):
    """Handoff example: 1,000 g chicken; rang 200 g/suất, luộc 250 g/suất; rau elsewhere."""
    group = DishGroup(name="Gà", display_order=1, is_deleted=False)
    session.add(group)
    await session.flush()
    chicken = await _ingredient(session, "Gà", 1000)
    greens = await _ingredient(session, "Rau", 1000)
    rang = await _dish(session, group, "Gà rang", [(chicken, 200)])
    luoc = await _dish(session, group, "Gà luộc", [(chicken, 250)])
    rau = await _dish(session, group, "Rau xào", [(greens, 100)])
    table = DiningTable(name="Bàn 1", is_deleted=False, status="Trống")
    session.add(table)
    await session.commit()
    await portions.recompute(session)
    portions._drain_queue()
    return chicken, rang, luoc, rau, table


def _by_dish(rows):
    return {row["MaMon"]: row for row in rows}


async def _stored(session, *dishes):
    rows = await portions.stored_for(session, [d.id for d in dishes])
    return [rows[d.id].portions for d in dishes]


async def test_hold_reduce_and_send_follow_the_handoff_example(session):
    _, rang, luoc, rau, table = await _chicken_menu(session)
    client = await _client(session)
    headers = await _headers(session)
    assert await _stored(session, rang, luoc, rau) == [5, 4, 10]

    held = await client.post(
        "/api/v1/sales/holds",
        json={"table_id": table.id, "dish_id": rang.id, "quantity": 2},
        headers=headers,
    )
    assert held.status_code == 201, held.text
    counts = _by_dish(held.json()["SoSuatMon"])
    # Only dishes using chicken come back; the greens dish is untouched.
    assert set(counts) == {rang.id, luoc.id}
    assert counts[rang.id]["SoSuatKhaDung"] == 3
    assert counts[luoc.id]["SoSuatKhaDung"] == 2
    hold_id = held.json()["MaGiuCho"]

    reduced = await client.patch(
        f"/api/v1/sales/holds/{hold_id}", json={"quantity": 1}, headers=headers
    )
    assert reduced.status_code == 200, reduced.text
    counts = _by_dish(reduced.json()["SoSuatMon"])
    assert (counts[rang.id]["SoSuatKhaDung"], counts[luoc.id]["SoSuatKhaDung"]) == (4, 3)
    versions = {dish_id: row["PhienBan"] for dish_id, row in counts.items()}

    sent = await client.post(
        "/api/v1/sales/orders",
        json={"MaBan": table.id, "lines": [{"MaMon": rang.id, "SoLuong": 1, "hold_id": hold_id}]},
        headers=headers,
    )
    assert sent.status_code == 201, sent.text
    # Stock and the hold fall by the same 200 g: available stays put, counted once only.
    await portions.recompute_changes(session, portions._drain_queue())
    assert await _stored(session, rang, luoc, rau) == [4, 3, 10]
    rows = await portions.stored_for(session, [rang.id, luoc.id])
    assert {dish_id: row.version for dish_id, row in rows.items()} == versions


async def test_releasing_a_hold_returns_the_counts(session):
    _, rang, luoc, _, table = await _chicken_menu(session)
    client = await _client(session)
    headers = await _headers(session)
    held = await client.post(
        "/api/v1/sales/holds",
        json={"table_id": table.id, "dish_id": luoc.id, "quantity": 4},
        headers=headers,
    )
    assert _by_dish(held.json()["SoSuatMon"])[rang.id]["SoSuatKhaDung"] == 0

    released = await client.delete(
        f"/api/v1/sales/holds/{held.json()['MaGiuCho']}", headers=headers
    )

    assert released.status_code == 200, released.text
    counts = _by_dish(released.json()["SoSuatMon"])
    assert (counts[rang.id]["SoSuatKhaDung"], counts[luoc.id]["SoSuatKhaDung"]) == (5, 4)


async def test_menu_and_poll_read_the_stored_counts(session):
    _, rang, luoc, rau, table = await _chicken_menu(session)
    client = await _client(session)
    headers = await _headers(session)
    await client.post(
        "/api/v1/sales/holds",
        json={"table_id": table.id, "dish_id": rang.id, "quantity": 5},
        headers=headers,
    )

    menu = _by_dish(
        (await client.get("/api/v1/catalog/dishes?size=200", headers=headers)).json()["items"]
    )
    poll = await client.get("/api/v1/catalog/dishes/portions", headers=headers)

    assert menu[rang.id]["SoSuatKhaDung"] == 0
    assert menu[rang.id]["TrangThai"] == "Hết nguyên liệu"
    assert menu[luoc.id]["TrangThai"] == "Hết nguyên liệu"
    assert menu[rau.id]["TrangThai"] == "Hoạt động"
    assert poll.status_code == 200, poll.text
    polled = _by_dish(poll.json())
    assert polled[rang.id]["SoSuatKhaDung"] == 0
    assert polled[rau.id]["SoSuatKhaDung"] == 10
    assert polled[rau.id]["TrangThai"] == "Hoạt động"


async def test_menu_fills_a_dish_that_has_no_stored_row_yet(session):
    _, rang, _, _, _ = await _chicken_menu(session)
    client = await _client(session)
    headers = await _headers(session)
    await session.delete(await session.get(DishPortion, rang.id))
    await session.commit()

    menu = _by_dish(
        (await client.get("/api/v1/catalog/dishes?size=200", headers=headers)).json()["items"]
    )

    assert menu[rang.id]["SoSuatKhaDung"] == 5
    assert await _stored(session, rang) == [5]


async def test_a_stock_write_queues_only_the_dishes_using_that_ingredient(session):
    chicken, rang, luoc, rau, _ = await _chicken_menu(session)
    session.add(
        IngredientLot(
            ingredient_id=chicken.id,
            quantity_remaining=1000,
            status="Còn hạn",
            received_at=business_date.now(),
        )
    )
    await session.commit()

    views = await portions.recompute_changes(session, portions._drain_queue())

    assert {view.dish_id: view.portions for view in views} == {rang.id: 10, luoc.id: 8}
    assert await _stored(session, rau) == [10]


async def test_a_rolled_back_write_queues_nothing(session):
    chicken, *_ = await _chicken_menu(session)
    session.add(
        IngredientLot(
            ingredient_id=chicken.id,
            quantity_remaining=1000,
            status="Còn hạn",
            received_at=business_date.now(),
        )
    )
    await session.flush()
    await session.rollback()

    assert not portions._drain_queue()


async def test_a_recipe_change_recomputes_its_dish(session):
    _, rang, *_ = await _chicken_menu(session)
    item = (
        await session.execute(select(RecipeItem).join(Recipe).where(Recipe.dish_id == rang.id))
    ).scalar_one()
    item.quantity = 500
    await session.commit()

    await portions.recompute_changes(session, portions._drain_queue())

    assert await _stored(session, rang) == [2]


async def test_the_tick_returns_expired_holds_to_the_count(session):
    _, rang, luoc, _, table = await _chicken_menu(session)
    client = await _client(session)
    headers = await _headers(session)
    held = await client.post(
        "/api/v1/sales/holds",
        json={"table_id": table.id, "dish_id": rang.id, "quantity": 5},
        headers=headers,
    )
    reservation = await session.get(Reservation, held.json()["MaGiuCho"])
    reservation.expires_at = business_date.now() - timedelta(seconds=1)
    await session.commit()
    portions._drain_queue()

    factory = _same_session(session)
    clock = portions._Clock()
    await portions.tick(factory, clock, full_every_seconds=300)
    await portions.drain(factory)

    assert await _stored(session, rang, luoc) == [5, 4]


async def test_a_dish_without_a_recipe_is_never_reported_short(session):
    group = DishGroup(name="Nước", display_order=1, is_deleted=False)
    session.add(group)
    await session.flush()
    dish = Dish(name="Trà đá", group_id=group.id, is_deleted=False, missing_recipe=False)
    session.add(dish)
    await session.commit()

    [view] = await portions.recompute(session, [dish.id])

    assert view.portions is None
    assert view.status == "Hoạt động"


async def test_a_failed_recompute_still_answers_the_committed_hold(session, monkeypatch):
    _, rang, _, _, table = await _chicken_menu(session)
    client = await _client(session)
    headers = await _headers(session)

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("lock wait timeout")

    monkeypatch.setattr(portions, "recompute_changes", _boom)
    held = await client.post(
        "/api/v1/sales/holds",
        json={"table_id": table.id, "dish_id": rang.id, "quantity": 1},
        headers=headers,
    )

    assert held.status_code == 201, held.text
    assert held.json()["SoSuatMon"] == []
    assert await session.get(Reservation, held.json()["MaGiuCho"]) is not None
    # The worker gets the changes instead.
    assert portions._drain_queue()


async def test_pausing_a_dish_moves_its_version_with_an_unchanged_count(session):
    _, rang, *_ = await _chicken_menu(session)
    before = (await portions.stored_for(session, [rang.id]))[rang.id].version
    rang.manual_paused = True
    await session.commit()

    [view] = await portions.recompute_changes(session, portions._drain_queue())

    assert (view.portions, view.status) == (5, "Tạm dừng phục vụ")
    assert view.version > before
