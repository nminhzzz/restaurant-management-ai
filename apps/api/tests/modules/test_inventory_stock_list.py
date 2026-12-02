"""FR-INV-07 low-stock flag, FR-INV-12 stock listing with search/filter."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_session
from app.core.security import create_access_token, hash_password
from app.main import app
from app.modules.catalog.models import Ingredient
from app.modules.inventory.models import IngredientLot
from app.modules.settings.models import User
from app.modules.settings.service import seed_reference_data


async def _make_client(session):
    async def _get_session():
        yield session

    app.dependency_overrides[get_session] = _get_session
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _headers(session, role="WAREHOUSE", username="kho03"):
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


@pytest.mark.anyio
async def test_low_stock_uses_ingredient_threshold_when_set(session):
    ing = Ingredient(name="Muối", unit="kg", min_stock=10, stock_qty=3, is_deleted=False)
    session.add(ing)
    await session.flush()
    await session.commit()
    client = await _make_client(session)
    h, _ = await _headers(session)
    r = await client.get("/api/v1/inventory/stock", headers=h)
    assert r.status_code == 200
    row = next(x for x in r.json()["items"] if x["MaNguyenLieu"] == ing.id)
    assert row["MucTonToiThieuApDung"] == 10
    assert row["CanhBaoTonThap"] is True


@pytest.mark.anyio
async def test_low_stock_falls_back_to_system_default_when_ingredient_threshold_is_null(session):
    # System default is seeded at 5 (see seed_reference_data).
    ing = Ingredient(name="Đường", unit="kg", min_stock=None, stock_qty=3, is_deleted=False)
    session.add(ing)
    await session.flush()
    await session.commit()
    client = await _make_client(session)
    h, _ = await _headers(session)
    r = await client.get("/api/v1/inventory/stock", headers=h)
    row = next(x for x in r.json()["items"] if x["MaNguyenLieu"] == ing.id)
    assert row["MucTonToiThieuApDung"] == 5
    assert row["CanhBaoTonThap"] is True


@pytest.mark.anyio
async def test_an_own_threshold_of_zero_is_honoured_not_replaced_by_the_default(session):
    ing = Ingredient(name="Muối", unit="kg", min_stock=0, stock_qty=3, is_deleted=False)
    session.add(ing)
    await session.flush()
    await session.commit()
    client = await _make_client(session)
    h, _ = await _headers(session)
    r = await client.get("/api/v1/inventory/stock", headers=h)
    row = next(x for x in r.json()["items"] if x["MaNguyenLieu"] == ing.id)
    assert row["MucTonToiThieuApDung"] == 0
    assert row["CanhBaoTonThap"] is False


@pytest.mark.anyio
async def test_stock_above_threshold_not_flagged(session):
    ing = Ingredient(name="Gạo tẻ", unit="kg", min_stock=2, stock_qty=50, is_deleted=False)
    session.add(ing)
    await session.flush()
    session.add(IngredientLot(ingredient_id=ing.id, quantity_remaining=50, received_quantity=50))
    await session.flush()
    await session.commit()
    client = await _make_client(session)
    h, _ = await _headers(session)
    r = await client.get("/api/v1/inventory/stock", headers=h)
    row = next(x for x in r.json()["items"] if x["MaNguyenLieu"] == ing.id)
    assert row["CanhBaoTonThap"] is False


@pytest.mark.anyio
async def test_stock_search_by_name(session):
    session.add_all(
        [
            Ingredient(name="Cà chua", unit="kg", min_stock=1, stock_qty=10, is_deleted=False),
            Ingredient(name="Cà rốt", unit="kg", min_stock=1, stock_qty=10, is_deleted=False),
            Ingredient(name="Hành tây", unit="kg", min_stock=1, stock_qty=10, is_deleted=False),
        ]
    )
    await session.flush()
    await session.commit()
    client = await _make_client(session)
    h, _ = await _headers(session)
    r = await client.get("/api/v1/inventory/stock?search=Cà", headers=h)
    assert r.status_code == 200
    names = {row["TenNguyenLieu"] for row in r.json()["items"]}
    assert names == {"Cà chua", "Cà rốt"}


@pytest.mark.anyio
async def test_stock_filter_alerting_true_returns_only_low_rows(session):
    low = Ingredient(name="A1", unit="kg", min_stock=10, stock_qty=1, is_deleted=False)
    high = Ingredient(name="A2", unit="kg", min_stock=1, stock_qty=100, is_deleted=False)
    session.add_all([low, high])
    await session.flush()
    session.add_all(
        [
            IngredientLot(ingredient_id=low.id, quantity_remaining=1, received_quantity=1),
            IngredientLot(ingredient_id=high.id, quantity_remaining=100, received_quantity=100),
        ]
    )
    await session.flush()
    await session.commit()
    client = await _make_client(session)
    h, _ = await _headers(session)
    r = await client.get("/api/v1/inventory/stock?alerting=true", headers=h)
    names = {row["TenNguyenLieu"] for row in r.json()["items"]}
    assert names == {"A1"}


@pytest.mark.anyio
async def test_stock_total_reflects_all_rows_across_pages(session):
    """FR-INV-12: `total` must count every matching row, not just the page returned."""
    session.add_all(
        [
            Ingredient(name=f"NL{i}", unit="kg", min_stock=1, stock_qty=10, is_deleted=False)
            for i in range(5)
        ]
    )
    await session.flush()
    await session.commit()
    client = await _make_client(session)
    h, _ = await _headers(session)
    r = await client.get("/api/v1/inventory/stock?page=1&page_size=2", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] >= 5
    assert len(body["items"]) == 2


@pytest.mark.anyio
async def test_deleted_ingredient_excluded_from_stock_list(session):
    ing = Ingredient(name="Đã xóa", unit="kg", min_stock=1, stock_qty=10, is_deleted=True)
    session.add(ing)
    await session.flush()
    await session.commit()
    client = await _make_client(session)
    h, _ = await _headers(session)
    r = await client.get("/api/v1/inventory/stock", headers=h)
    ids = {row["MaNguyenLieu"] for row in r.json()["items"]}
    assert ing.id not in ids


@pytest.mark.anyio
async def test_stock_rows_warn_about_lots_near_or_past_expiry(session):
    """FR-INV-14: a lot warns once less than 30% of its shelf life is left."""
    from datetime import timedelta

    from app.modules.inventory.models import IngredientLot
    from app.shared import business_date

    ing = Ingredient(name="Sữa", unit="l", min_stock=0, stock_qty=10, is_deleted=False)
    session.add(ing)
    await session.flush()
    today = business_date.business_date_of(business_date.now())
    session.add_all(
        [
            IngredientLot(
                ingredient_id=ing.id,
                quantity_remaining=4,
                status="Còn hạn",
                received_at=business_date.now() - timedelta(days=9),
                expiry_date=today + timedelta(days=1),
            ),
            IngredientLot(
                ingredient_id=ing.id,
                quantity_remaining=2,
                status="Còn hạn",
                received_at=business_date.now(),
                expiry_date=today - timedelta(days=1),
            ),
            IngredientLot(
                ingredient_id=ing.id,
                quantity_remaining=4,
                status="Còn hạn",
                received_at=business_date.now(),
                expiry_date=today + timedelta(days=30),
            ),
        ]
    )
    await session.commit()
    client = await _make_client(session)
    h, _ = await _headers(session)

    r = await client.get("/api/v1/inventory/stock", headers=h)

    row = next(x for x in r.json()["items"] if x["MaNguyenLieu"] == ing.id)
    assert row["SoLoHetHan"] == 1
    assert row["SoLoSapHetHan"] == 1
    assert row["CanhBaoHanSuDung"] is True
    assert row["HanSuDungGanNhat"] == (today - timedelta(days=1)).isoformat()
