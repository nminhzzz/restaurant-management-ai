"""Stored lot status (document 04 F.21, BR-LOT-01).

The status is saved on the lot and refreshed in the same transaction as every stock change.
"Đã hủy" is final (the source receipt was cancelled). Otherwise, in this order: nothing left ->
"Đã dùng hết"; past its expiry -> "Hết hạn"; less than 30% of its shelf life left -> "Sắp hết hạn";
else "Còn hạn". A lot without an expiry date is never "Hết hạn" or "Sắp hết hạn".

The shelf life runs from the calendar day the lot was received to its expiry date; no manufacture
date is recorded. A lot on its last day always warns, even one received that same day.
"""

import asyncio
import logging
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Integer, case, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.functions import FunctionElement

from app.modules.inventory.models import IngredientLot
from app.shared import business_date
from app.shared.enums import LotStatus

# "Sắp hết hạn" once the days left fall below 3/10 of the shelf life (integer maths, no rounding).
WARNING_SHARE_NUMERATOR = 3
WARNING_SHARE_DENOMINATOR = 10

logger = logging.getLogger(__name__)


def _received_on(received_at: datetime | date | None, today: date) -> date:
    if received_at is None:
        return today
    return received_at.date() if isinstance(received_at, datetime) else received_at


def is_expiring(expiry: date, received_at: datetime | date | None, today: date) -> bool:
    """True for a lot not yet expired with less than 30% of its shelf life left."""
    left = (expiry - today).days
    shelf = max((expiry - _received_on(received_at, today)).days, 1)
    return left >= 0 and left * WARNING_SHARE_DENOMINATOR < shelf * WARNING_SHARE_NUMERATOR


class _DaysBetween(FunctionElement[int]):
    """Whole days from `earlier` to `later`, on both MySQL and the SQLite test database."""

    type = Integer()
    inherit_cache = True


@compiles(_DaysBetween, "mysql")
def _days_between_mysql(element, compiler, **kw):
    later, earlier = list(element.clauses)
    return f"DATEDIFF({compiler.process(later, **kw)}, {compiler.process(earlier, **kw)})"


@compiles(_DaysBetween, "sqlite")
def _days_between_sqlite(element, compiler, **kw):
    later, earlier = (compiler.process(c, **kw) for c in element.clauses)
    return f"CAST(julianday(date({later})) - julianday(date({earlier})) AS INTEGER)"


def expiring_clause(today: date) -> ColumnElement[bool]:
    """SQL twin of `is_expiring`, for list filters and counts."""
    expiry = IngredientLot.expiry_date
    left = _DaysBetween(expiry, literal(today))
    shelf = _DaysBetween(expiry, IngredientLot.received_at)
    shelf_at_least_one = case((shelf < 1, 1), else_=shelf)
    return (
        expiry.is_not(None)
        & (expiry >= today)
        & (left * WARNING_SHARE_DENOMINATOR < shelf_at_least_one * WARNING_SHARE_NUMERATOR)
    )


def derive_lot_status(lot: IngredientLot, today: date) -> str:
    if lot.status == LotStatus.DA_HUY.value:
        return LotStatus.DA_HUY.value
    if Decimal(str(lot.quantity_remaining)) <= 0:
        return LotStatus.DA_DUNG_HET.value
    if lot.expiry_date is not None:
        if lot.expiry_date < today:
            return LotStatus.HET_HAN.value
        if is_expiring(lot.expiry_date, lot.received_at, today):
            return LotStatus.SAP_HET_HAN.value
    return LotStatus.CON_HAN.value


async def sync_lot_status(session: AsyncSession, lot: IngredientLot) -> None:
    today = business_date.business_date_of(business_date.now())
    lot.status = derive_lot_status(lot, today)


async def refresh_all_lot_statuses(session: AsyncSession) -> int:
    """Re-derive every lot status; returns how many lots changed.

    Time alone moves a lot to "Sắp hết hạn" or "Hết hạn", with no stock transaction to trigger
    `sync_lot_status`, so this runs on a schedule and once after the rule was introduced.
    """
    schedule = await business_date.load_business_date_schedule(session)
    with business_date.business_date_schedule(schedule):
        today = business_date.business_date_of(business_date.now())
    rows = (
        await session.execute(
            select(
                IngredientLot.id,
                IngredientLot.status,
                IngredientLot.quantity_remaining,
                IngredientLot.expiry_date,
                IngredientLot.received_at,
            ).where(IngredientLot.status != LotStatus.DA_HUY.value)
        )
    ).all()
    changed = 0
    for lot_id, status, remaining, expiry, received_at in rows:
        probe = IngredientLot(
            status=status, quantity_remaining=remaining, expiry_date=expiry, received_at=received_at
        )
        wanted = derive_lot_status(probe, today)
        if wanted == status:
            continue
        # The rows were read a moment ago. Write only if the lot is still exactly as it was read:
        # a receipt cancelled, or stock drawn or returned, in between has already stored the
        # right status in its own transaction, and "Đã hủy" must stay final.
        result = await session.execute(
            update(IngredientLot)
            .where(
                IngredientLot.id == lot_id,
                IngredientLot.status == status,
                IngredientLot.status != LotStatus.DA_HUY.value,
                IngredientLot.quantity_remaining == remaining,
            )
            .values(status=wanted)
            .execution_options(synchronize_session=False)
        )
        changed += int(getattr(result, "rowcount", 0) or 0)
    return changed


async def lot_status_tick(*, factory: async_sessionmaker[AsyncSession] | None = None) -> int:
    if factory is None:
        from app.core.database import get_session_factory

        factory = get_session_factory()
    async with factory() as session:
        try:
            changed = await refresh_all_lot_statuses(session)
            await session.commit()
        except Exception:
            await session.rollback()
            raise
    # The proposal has its own transaction and failure handling, so a problem there never
    # undoes or hides the status refresh above.
    from app.modules.inventory.service import propose_expiry_write_off

    try:
        async with factory() as session:
            try:
                schedule = await business_date.load_business_date_schedule(session)
                with business_date.business_date_schedule(schedule):
                    await propose_expiry_write_off(session)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
    except Exception:
        logger.exception("Expiry write-off proposal failed")
    return changed


if __name__ == "__main__":
    print(f"{asyncio.run(lot_status_tick())} lot status(es) updated")
