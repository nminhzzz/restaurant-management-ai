"""Lot list filters, receipt filter on the ledger, and the 30% shelf-life expiry warning."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.modules.catalog.models import Ingredient
from app.modules.inventory.lot_status import derive_lot_status, is_expiring
from app.modules.inventory.models import IngredientLot
from app.shared import business_date
from tests.modules.test_inventory_costing import _headers, _ingredient, _make_client, _receive

pytestmark = pytest.mark.anyio

D = date(2026, 12, 1)


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (D, False),  # 10 of 10 days left
        (D + timedelta(days=7), False),  # 3 of 10 days left: exactly 30%, not below
        (D + timedelta(days=8), True),  # 2 of 10 days left
        (D + timedelta(days=10), True),  # last usable day
        (D + timedelta(days=11), False),  # expired is its own state
    ],
)
def test_a_lot_warns_once_less_than_30_percent_of_its_shelf_life_is_left(today, expected):
    assert is_expiring(D + timedelta(days=10), datetime(2026, 12, 1, 9, 30), today) is expected


def test_a_lot_received_on_its_expiry_day_still_warns():
    assert is_expiring(D, datetime(2026, 12, 1, 8), D) is True


def test_the_stored_status_follows_the_shelf_life_share():
    lot = IngredientLot(
        quantity_remaining=Decimal(2),
        received_at=datetime(2026, 11, 1, 8),
        expiry_date=date(2026, 12, 1),
        status="Còn hạn",
    )
    assert derive_lot_status(lot, date(2026, 11, 21)) == "Còn hạn"  # 10 of 30 days left
    assert derive_lot_status(lot, date(2026, 11, 23)) == "Sắp hết hạn"  # 8 of 30 days left


async def _lot(session, ingredient, *, received_days_ago, expires_in, qty=3):
    now = business_date.now()
    today = business_date.business_date_of(now)
    lot = IngredientLot(
        ingredient_id=ingredient.id,
        quantity_remaining=qty,
        received_quantity=qty,
        received_at=now - timedelta(days=received_days_ago),
        expiry_date=None if expires_in is None else today + timedelta(days=expires_in),
        is_adjustment=True,
    )
    session.add(lot)
    await session.flush()
    return lot


async def test_lists_and_stock_use_the_same_30_percent_rule(session):
    from app.modules.inventory.queries import list_lots, list_stock

    ingredient = Ingredient(name="Kem tươi", unit="l", stock_qty=9, min_stock=0)
    session.add(ingredient)
    await session.flush()
    old = await _lot(session, ingredient, received_days_ago=20, expires_in=2)  # 2 of 22 left
    fresh = await _lot(session, ingredient, received_days_ago=0, expires_in=2)  # 2 of 2 left
    plain = await _lot(session, ingredient, received_days_ago=5, expires_in=None)

    rows, _ = await list_lots(session, ingredient_id=ingredient.id)
    states = {row["MaLoNguyenLieu"]: row["TrangThai"] for row in rows}
    assert states == {old.id: "Sắp hết hạn", fresh.id: "Còn hạn", plain.id: "Còn hạn"}
    expiring, _ = await list_lots(session, ingredient_id=ingredient.id, status="Sắp hết hạn")
    assert [row["MaLoNguyenLieu"] for row in expiring] == [old.id]

    stock, _ = await list_stock(session, search="Kem tươi")
    assert stock[0]["SoLoSapHetHan"] == 1
    assert stock[0]["CanhBaoHanSuDung"] is True


async def test_lots_filter_by_name_received_date_and_expiry_and_sort_newest_first(session):
    from app.modules.inventory.queries import list_lots

    milk = Ingredient(name="Sữa tươi", unit="l", stock_qty=9, min_stock=0)
    salt = Ingredient(name="Muối hạt", unit="kg", stock_qty=3, min_stock=0)
    session.add_all([milk, salt])
    await session.flush()
    oldest = await _lot(session, milk, received_days_ago=10, expires_in=30)
    middle = await _lot(session, milk, received_days_ago=5, expires_in=60)
    newest = await _lot(session, milk, received_days_ago=1, expires_in=90)
    await _lot(session, salt, received_days_ago=1, expires_in=None)
    today = business_date.business_date_of(business_date.now())
    received_day = business_date.now().date()

    def ids(rows):
        return [row["MaLoNguyenLieu"] for row in rows]

    by_name, total = await list_lots(session, search="sữa", newest_first=True)
    assert (ids(by_name), total) == ([newest.id, middle.id, oldest.id], 3)
    by_name_oldest, _ = await list_lots(session, search="sữa")
    assert ids(by_name_oldest) == [oldest.id, middle.id, newest.id]

    received, _ = await list_lots(
        session,
        search="sữa",
        received_from=received_day - timedelta(days=6),
        received_to=received_day - timedelta(days=5),
    )
    assert ids(received) == [middle.id]

    expiring, _ = await list_lots(
        session, search="sữa", expiry_from=today + timedelta(days=31), newest_first=True
    )
    assert ids(expiring) == [newest.id, middle.id]
    within, _ = await list_lots(session, search="sữa", expiry_to=today + timedelta(days=30))
    assert ids(within) == [oldest.id]


async def test_the_ledger_filters_by_receipt_and_ingredient_name_over_http(session):
    rice = await _ingredient(session, "Gạo tám")
    beans = await _ingredient(session, "Đậu xanh")
    client = await _make_client(session)
    headers, _ = await _headers(session)
    first = await _receive(client, headers, rice.id, 5, 1000)
    await _receive(client, headers, rice.id, 2, 1100)
    await _receive(client, headers, beans.id, 4, 900)

    by_receipt = await client.get(
        f"/api/v1/inventory/movements?receipt_id={first}", headers=headers
    )
    by_name = await client.get("/api/v1/inventory/movements?search=gạo", headers=headers)
    newest_lots = await client.get("/api/v1/inventory/lots?search=gạo&sort=newest", headers=headers)

    assert by_receipt.status_code == 200, by_receipt.text
    assert [(m["TenNguyenLieu"], m["SoLuongThayDoi"]) for m in by_receipt.json()["items"]] == [
        ("Gạo tám", 5)
    ]
    assert {m["TenNguyenLieu"] for m in by_name.json()["items"]} == {"Gạo tám"}
    assert by_name.json()["total"] == 2
    assert [lot["SoLuongConLai"] for lot in newest_lots.json()["items"]] == [2, 5]
    bad_sort = await client.get("/api/v1/inventory/lots?sort=random", headers=headers)
    assert bad_sort.status_code == 422
