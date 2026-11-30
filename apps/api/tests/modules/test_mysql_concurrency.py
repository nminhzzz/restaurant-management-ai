"""Races that only a real MySQL can show: SQLite ignores `SELECT ... FOR UPDATE`.

All cases need a migrated, disposable MySQL database with no dishes waiting in the kitchen
and no unsent selections (a stocktake cannot open otherwise):

    MYSQL_TEST_DATABASE_URL=mysql+asyncmy://.../restaurant_test pytest -m integration \
        tests/modules/test_mysql_concurrency.py
"""

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core import database
from app.core.errors import BusinessRuleError
from app.modules.catalog import service as catalog
from app.modules.catalog.models import DiningTable, Ingredient
from app.modules.inventory import service as inventory
from app.modules.inventory.models import IngredientLot, StockIssue, StockIssueLine, Stocktake
from app.modules.sales import orders
from app.modules.settings import service as settings
from app.shared import business_date
from app.shared.roles import Role

pytestmark = pytest.mark.integration

DISPOSABLE_PREFIXES = ("restaurant_test", "restaurant_acceptance", "restaurant_verify")
SEND_ROUNDS = 20
STOCKTAKE_ROUNDS = 100
PROPOSAL_ROUNDS = 20


@asynccontextmanager
async def _application_on_test_database():
    """Point the application's own engines at the disposable database for one test."""
    url = os.environ.get("MYSQL_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set MYSQL_TEST_DATABASE_URL to a migrated, disposable MySQL database")
    if not (make_url(url).database or "").startswith(DISPOSABLE_PREFIXES):
        pytest.fail(f"MYSQL_TEST_DATABASE_URL must name one of {DISPOSABLE_PREFIXES}")
    previous = (database._engine, database._counter_engine, database._session_factory)
    engine = create_async_engine(url, pool_pre_ping=True)
    database._engine, database._counter_engine, database._session_factory = engine, None, None
    try:
        yield database.get_session_factory()
    finally:
        if database._counter_engine is not None:
            await database._counter_engine.dispose()
        await engine.dispose()
        database._engine, database._counter_engine, database._session_factory = previous


async def _reference_data(factory) -> None:
    async with factory() as session:
        await settings.seed_reference_data(session)
        await session.commit()


@pytest.mark.asyncio
async def test_two_cashiers_sending_to_the_same_free_table_get_one_order():
    """TC-SALE-49: one order takes the table; the other send is refused and draws nothing."""
    async with _application_on_test_database() as factory:
        await _reference_data(factory)
        tag = uuid4().hex[:8]
        async with factory() as session:
            cashiers = [
                (
                    await settings.create_user(
                        session,
                        None,
                        f"tn_{tag}_{index}",
                        "mat-khau-thu",
                        "Thu ngân",
                        None,
                        Role.CASHIER,
                    )
                ).id
                for index in range(2)
            ]
            ingredient = await catalog.create_ingredient(session, None, f"NL {tag}", "g", 0, None)
            group = await catalog.create_group(session, None, f"Nhóm {tag}")
            dish = await catalog.create_dish(session, None, f"Món {tag}", group.id, None, 50000)
            await catalog.apply_price_directly(session, None, dish.id, Decimal(50000))
            await catalog.assign_recipe(session, None, dish.id, [(ingredient.id, Decimal(150))])
            await inventory.create_receipt(
                session,
                cashiers[0],
                None,
                None,
                [
                    {
                        "ingredient_id": ingredient.id,
                        "quantity": 150 * SEND_ROUNDS * 2,
                        "unit_price": 200,
                    }
                ],
            )
            tables = [
                (await catalog.create_table(session, None, f"Bàn {tag}-{index}")).id
                for index in range(SEND_ROUNDS)
            ]
            await session.commit()
            ingredient_id, dish_id = ingredient.id, dish.id

        async def send(cashier_id: int, table_id: int) -> int | None:
            async with factory() as session:
                try:
                    result = await orders.submit_order(
                        session,
                        {
                            "table_id": table_id,
                            "order_type": "Tại chỗ",
                            "lines": [{"MaMon": dish_id, "SoLuong": 1, "GhiChu": None}],
                        },
                        actor_id=cashier_id,
                    )
                    if result["rejected"]:
                        await session.rollback()
                        return None
                    await session.commit()
                    return result["order"].id
                except BusinessRuleError:
                    await session.rollback()
                    return None

        winners: list[int] = []
        try:
            for table_id in tables:
                sent = await asyncio.gather(*(send(cashier, table_id) for cashier in cashiers))
                accepted = [order_id for order_id in sent if order_id is not None]
                assert len(accepted) == 1, f"table {table_id}: {sent}"
                winners.extend(accepted)
                async with factory() as session:
                    table = await session.get(DiningTable, table_id)
                    assert table.current_order_id == accepted[0]
            async with factory() as session:
                stock = (await session.get(Ingredient, ingredient_id)).stock_qty
            # Only the accepted sends drew stock: one serving of 150 g per table.
            assert stock == 150 * SEND_ROUNDS * 2 - 150 * SEND_ROUNDS
        finally:
            # Waiting dishes would stop the next stocktake from opening.
            async with factory() as session:
                for order_id in winners:
                    await orders.cancel_order(
                        session, order_id, "dọn dữ liệu thử", actor_id=cashiers[0]
                    )
                await session.commit()


@pytest.mark.asyncio
async def test_a_receipt_racing_a_stocktake_is_either_counted_or_refused():
    """TC-INV-46: stock never changes between the opening of a session and its confirmation."""
    async with _application_on_test_database() as factory:
        await _reference_data(factory)
        tag = uuid4().hex[:8]
        async with factory() as session:
            ingredient_id = (
                await catalog.create_ingredient(session, None, f"NL kiểm kê {tag}", "g", 0, None)
            ).id
            keeper_id = (
                await settings.create_user(
                    session, None, f"bep_{tag}", "mat-khau-thu", "Bếp", None, Role.WAREHOUSE
                )
            ).id
            await session.commit()

        async def open_session() -> int:
            async with factory() as session:
                stocktake = await inventory.create_stocktake(session, keeper_id)
                await session.commit()
                return stocktake.id

        async def receive() -> bool:
            async with factory() as session:
                try:
                    await inventory.create_receipt(
                        session,
                        keeper_id,
                        None,
                        None,
                        [{"ingredient_id": ingredient_id, "quantity": 1, "unit_price": 1000}],
                    )
                    await session.commit()
                    return True
                except BusinessRuleError as error:
                    await session.rollback()
                    assert "kiểm kê" in error.message
                    return False

        async def stock() -> Decimal:
            async with factory() as session:
                return (await session.get(Ingredient, ingredient_id)).stock_qty

        outcomes = {True: 0, False: 0}
        for _ in range(STOCKTAKE_ROUNDS):
            before = await stock()
            stocktake_id, received = await asyncio.gather(open_session(), receive())
            outcomes[received] += 1
            at_opening = await stock()
            # Committed before the lock: counted. Arrived after it: refused, not half-applied.
            assert at_opening == before + (1 if received else 0)
            assert await receive() is False
            assert await stock() == at_opening

            async with factory() as session:
                counts = [
                    (row_id, quantity, None)
                    for row_id, quantity in await session.execute(
                        select(Ingredient.id, Ingredient.stock_qty).where(
                            Ingredient.is_deleted.is_(False)
                        )
                    )
                ]
                await inventory.record_counts(session, stocktake_id, counts)
                await inventory.confirm_stocktake(session, keeper_id, stocktake_id)
                await session.commit()
            assert await stock() == at_opening
            async with factory() as session:
                assert (await session.get(Stocktake, stocktake_id)).status == "Đã xác nhận"
        assert sum(outcomes.values()) == STOCKTAKE_ROUNDS


@pytest.mark.asyncio
async def test_two_concurrent_expiry_proposals_make_one_voucher_per_lot():
    """Both callers read before either proposes, so each InnoDB snapshot predates the lock wait."""
    async with _application_on_test_database() as factory:
        await _reference_data(factory)
        tag = uuid4().hex[:8]
        async with factory() as session:
            ingredient_id = (
                await catalog.create_ingredient(session, None, f"NL hết hạn {tag}", "g", 0, None)
            ).id
            keeper_id = (
                await settings.create_user(
                    session, None, f"bep_{tag}", "mat-khau-thu", "Bếp", None, Role.WAREHOUSE
                )
            ).id
            await session.commit()

        async def expired_lot() -> int:
            async with factory() as session:
                await inventory.create_receipt(
                    session,
                    keeper_id,
                    None,
                    None,
                    [{"ingredient_id": ingredient_id, "quantity": 1, "unit_price": 1000}],
                )
                lot = (
                    await session.execute(
                        select(IngredientLot)
                        .where(IngredientLot.ingredient_id == ingredient_id)
                        .order_by(IngredientLot.id.desc())
                        .limit(1)
                    )
                ).scalar_one()
                today = business_date.business_date_of(business_date.now())
                lot.expiry_date = today - timedelta(days=2)
                await session.commit()
                return lot.id

        async def propose(barrier: asyncio.Barrier) -> int | None:
            async with factory() as session:
                # The schedule read is what the real tick does first; it opens the snapshot.
                schedule = await business_date.load_business_date_schedule(session)
                await barrier.wait()
                with business_date.business_date_schedule(schedule):
                    issue = await inventory.propose_expiry_write_off(session)
                await session.commit()
                return None if issue is None else issue.id

        proposed: list[int] = []
        try:
            for _ in range(PROPOSAL_ROUNDS):
                lot_id = await expired_lot()
                barrier = asyncio.Barrier(2)
                results = await asyncio.gather(propose(barrier), propose(barrier))
                proposed.extend(issue_id for issue_id in results if issue_id is not None)
                async with factory() as session:
                    waiting = (
                        await session.execute(
                            select(func.count(func.distinct(StockIssue.id)))
                            .join(StockIssueLine, StockIssueLine.issue_id == StockIssue.id)
                            .where(
                                StockIssueLine.lot_id == lot_id,
                                StockIssue.status == "Chờ duyệt",
                            )
                        )
                    ).scalar_one()
                assert waiting == 1, f"lot {lot_id}: {results}"
                # A rejection is final for the lot, so the next round starts from a clean slate.
                async with factory() as session:
                    for issue_id in {i for i in results if i is not None}:
                        await inventory.reject_issue(session, issue_id, keeper_id)
                    await session.commit()
        finally:
            # Leave no proposal waiting for approval on the shared test database.
            async with factory() as session:
                for issue_id in proposed:
                    issue = await session.get(StockIssue, issue_id)
                    if issue is not None and issue.status == "Chờ duyệt":
                        await inventory.reject_issue(session, issue_id, keeper_id)
                await session.commit()


HOLD_ROUNDS = 10


@pytest.mark.asyncio
async def test_two_tills_holding_the_last_portion_store_the_true_count():
    """Handoff 2026-11-28: one hold wins the last portion; the stored count ends at 0.

    Both tills recompute right after their commits, so the recomputes overlap. The row lock
    on SO_SUAT_KHA_DUNG must keep a recompute that read before the winning hold from
    writing last.
    """
    from app.modules.sales import portions, reservations

    async with _application_on_test_database() as factory:
        await _reference_data(factory)
        tag = uuid4().hex[:8]
        async with factory() as session:
            cashiers = [
                (
                    await settings.create_user(
                        session,
                        None,
                        f"gs_{tag}_{i}",
                        "mat-khau-thu",
                        "Thu ngân",
                        None,
                        Role.CASHIER,
                    )
                ).id
                for i in range(2)
            ]
            ingredient = await catalog.create_ingredient(session, None, f"NL {tag}", "g", 0, None)
            group = await catalog.create_group(session, None, f"Nhóm {tag}")
            dish = await catalog.create_dish(session, None, f"Món {tag}", group.id, None, 50000)
            await catalog.apply_price_directly(session, None, dish.id, Decimal(50000))
            await catalog.assign_recipe(session, None, dish.id, [(ingredient.id, Decimal(100))])
            await inventory.create_receipt(
                session,
                cashiers[0],
                None,
                None,
                [
                    {
                        "ingredient_id": ingredient.id,
                        "quantity": 100 * HOLD_ROUNDS,
                        "unit_price": 200,
                    }
                ],
            )
            await session.commit()
            dish_id = dish.id

        async def hold(cashier_id: int, barrier: asyncio.Barrier) -> tuple[int, int] | None:
            async with factory() as session:
                await barrier.wait()
                try:
                    reservation = await reservations.create_hold(
                        session,
                        user_id=cashier_id,
                        selection_code=None,
                        table_id=None,
                        dish_id=dish_id,
                        quantity=1,
                    )
                except BusinessRuleError:
                    await session.rollback()
                    await portions.recompute(session, [dish_id])
                    return None
                await portions.commit_and_recompute(session)
                return reservation.id, cashier_id

        held: list[tuple[int, int]] = []
        try:
            for _ in range(HOLD_ROUNDS):
                # Every round releases its holds, so stock is back to HOLD_ROUNDS portions:
                # hold all but one so the two tills race for exactly the last portion.
                async with factory() as session:
                    filler = await reservations.create_hold(
                        session,
                        user_id=cashiers[0],
                        selection_code=None,
                        table_id=None,
                        dish_id=dish_id,
                        quantity=HOLD_ROUNDS - 1,
                    )
                    await session.commit()
                    held.append((filler.id, cashiers[0]))
                barrier = asyncio.Barrier(2)
                results = await asyncio.gather(*(hold(c, barrier) for c in cashiers))
                winners = [r for r in results if r is not None]
                assert len(winners) == 1, results
                held.extend(winners)
                async with factory() as session:
                    stored = (await portions.stored_for(session, [dish_id]))[dish_id]
                    assert stored.portions == 0
                async with factory() as session:
                    for hold_id, owner in held:
                        await reservations.release_hold(session, hold_id=hold_id, user_id=owner)
                    await session.commit()
                held.clear()
        finally:
            async with factory() as session:
                for hold_id, owner in held:
                    await reservations.release_hold(session, hold_id=hold_id, user_id=owner)
                await session.commit()
