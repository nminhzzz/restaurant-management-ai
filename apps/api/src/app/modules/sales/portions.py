"""Stored portion counts for the order screen (handoff 2026-11-28, việc 1).

Holds and stock still decide whether a hold succeeds (`reservations`). This module only keeps
`SO_SUAT_KHA_DUNG` current so reading the menu does not recompute every dish:

* an ORM listener records which ingredients, recipes and dishes a transaction touched;
* after commit those changes go to an in-process queue that a worker drains at once;
* the hold endpoints take their own changes and recompute inline to answer with fresh counts;
* a periodic tick catches what only time changes (hold/lot expiry, a new Business Date).
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

from app.modules.catalog.models import Dish, DishPortion, Ingredient, Recipe, RecipeItem
from app.modules.inventory.models import IngredientLot, StockMovement
from app.modules.sales import reservations
from app.modules.sales.models import Reservation
from app.shared import business_date
from app.shared.base import clock_now
from app.shared.enums import VersionStatus

logger = logging.getLogger(__name__)

STATUS_DELETED = "Đã xóa"
STATUS_DRAFT = "Nháp"
STATUS_SHORT = "Hết nguyên liệu"
STATUS_PAUSED = "Tạm dừng phục vụ"
STATUS_ACTIVE = "Hoạt động"

_INFO_KEY = "dish_portion_changes"


@dataclass
class Changes:
    ingredient_ids: set[int] = field(default_factory=set)
    # Recipes whose ingredients a hold took or gave back.
    held_recipe_ids: set[int] = field(default_factory=set)
    # Recipes that were edited: only their own dish is affected.
    edited_recipe_ids: set[int] = field(default_factory=set)
    dish_ids: set[int] = field(default_factory=set)
    # Dishes whose flags or recipe changed: their status may move with the count unchanged.
    edited_dish_ids: set[int] = field(default_factory=set)

    def __bool__(self) -> bool:
        return bool(
            self.ingredient_ids
            or self.held_recipe_ids
            or self.edited_recipe_ids
            or self.dish_ids
            or self.edited_dish_ids
        )

    def merge(self, other: "Changes") -> None:
        self.ingredient_ids |= other.ingredient_ids
        self.held_recipe_ids |= other.held_recipe_ids
        self.edited_recipe_ids |= other.edited_recipe_ids
        self.dish_ids |= other.dish_ids
        self.edited_dish_ids |= other.edited_dish_ids


@dataclass(frozen=True)
class PortionView:
    dish_id: int
    portions: int | None
    status: str
    version: int

    def out(self) -> dict[str, int | str | None]:
        return {
            "MaMon": self.dish_id,
            "SoSuatKhaDung": self.portions,
            "TrangThai": self.status,
            "PhienBan": self.version,
        }


def display_status(dish: Dish, portions: int | None) -> str:
    """Same order of precedence as `catalog.service.display_status_for`."""
    if dish.is_deleted:
        return STATUS_DELETED
    if dish.missing_recipe:
        return STATUS_DRAFT
    if portions is not None and portions <= 0:
        return STATUS_SHORT
    if dish.manual_paused:
        return STATUS_PAUSED
    return STATUS_ACTIVE


# --- change capture -------------------------------------------------------------------


def _pending(session: Session) -> Changes:
    changes = session.info.get(_INFO_KEY)
    if changes is None:
        changes = Changes()
        session.info[_INFO_KEY] = changes
    return changes


def _record(changes: Changes, obj: object) -> None:
    if isinstance(obj, (IngredientLot, StockMovement)) and obj.ingredient_id is not None:
        changes.ingredient_ids.add(int(obj.ingredient_id))
    elif isinstance(obj, Ingredient) and obj.id is not None:
        changes.ingredient_ids.add(int(obj.id))
    elif isinstance(obj, Reservation):
        if obj.recipe_id is not None:
            changes.held_recipe_ids.add(int(obj.recipe_id))
        if obj.dish_id is not None:
            changes.dish_ids.add(int(obj.dish_id))
    elif isinstance(obj, Recipe) and obj.dish_id is not None:
        changes.edited_dish_ids.add(int(obj.dish_id))
    elif isinstance(obj, RecipeItem) and obj.recipe_id is not None:
        changes.edited_recipe_ids.add(int(obj.recipe_id))
    elif isinstance(obj, Dish) and obj.id is not None:
        changes.edited_dish_ids.add(int(obj.id))


@event.listens_for(Session, "after_flush")
def _after_flush(session: Session, _flush_context: object) -> None:
    # After the flush new rows have their ids; the collections still list what was flushed.
    changes = _pending(session)
    for obj in (*session.new, *session.dirty, *session.deleted):
        _record(changes, obj)


@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    changes = session.info.pop(_INFO_KEY, None)
    if changes:
        _enqueue(changes)


@event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    session.info.pop(_INFO_KEY, None)


async def take_changes(session: AsyncSession) -> Changes:
    """Claim this session's changes so they are recomputed by the caller, not the worker."""
    await session.flush()
    return session.sync_session.info.pop(_INFO_KEY, None) or Changes()


# --- in-process queue -----------------------------------------------------------------

_queued = Changes()
_wakeup: asyncio.Event | None = None


def _enqueue(changes: Changes) -> None:
    _queued.merge(changes)
    if _wakeup is not None:
        _wakeup.set()


def _drain_queue() -> Changes:
    global _queued
    taken, _queued = _queued, Changes()
    return taken


# --- recompute ------------------------------------------------------------------------


async def _affected_dishes(session: AsyncSession, changes: Changes) -> tuple[set[int], set[int]]:
    """(dishes to recompute, dishes whose status may change even with an unchanged count)."""
    edited = set(changes.edited_dish_ids)
    dish_ids = set(changes.dish_ids)
    ingredient_ids = set(changes.ingredient_ids)
    if changes.held_recipe_ids:
        rows = await session.execute(
            select(RecipeItem.ingredient_id).where(
                RecipeItem.recipe_id.in_(changes.held_recipe_ids)
            )
        )
        ingredient_ids.update(int(i) for (i,) in rows)
    if changes.edited_recipe_ids:
        rows = await session.execute(
            select(Recipe.dish_id).where(Recipe.id.in_(changes.edited_recipe_ids))
        )
        edited.update(int(d) for (d,) in rows)
    if ingredient_ids:
        rows = await session.execute(
            select(Recipe.dish_id)
            .join(RecipeItem, RecipeItem.recipe_id == Recipe.id)
            .where(
                RecipeItem.ingredient_id.in_(ingredient_ids),
                Recipe.status == VersionStatus.HIEU_LUC.value,
            )
            .distinct()
        )
        dish_ids.update(int(d) for (d,) in rows)
    return dish_ids | edited, edited


async def _ensure_rows(session: AsyncSession, dish_ids: set[int]) -> None:
    existing = {
        int(d)
        for (d,) in await session.execute(
            select(DishPortion.dish_id).where(DishPortion.dish_id.in_(dish_ids))
        )
    }
    missing = sorted(dish_ids - existing)
    if not missing:
        return
    known = {int(d) for (d,) in await session.execute(select(Dish.id).where(Dish.id.in_(missing)))}
    session.add_all(
        DishPortion(dish_id=dish_id, portions=None, version=0)
        for dish_id in missing
        if dish_id in known
    )


async def _views(session: AsyncSession, rows: Iterable[DishPortion]) -> list[PortionView]:
    by_id = {row.dish_id: row for row in rows}
    if not by_id:
        return []
    dishes = (
        await session.execute(
            select(Dish).where(Dish.id.in_(list(by_id))).execution_options(populate_existing=True)
        )
    ).scalars()
    return sorted(
        (
            PortionView(
                dish_id=dish.id,
                portions=by_id[dish.id].portions,
                status=display_status(dish, by_id[dish.id].portions),
                version=int(by_id[dish.id].version),
            )
            for dish in dishes
        ),
        key=lambda view: view.dish_id,
    )


async def recompute(
    session: AsyncSession,
    dish_ids: Iterable[int] | None = None,
    *,
    edited: Iterable[int] = (),
) -> list[PortionView]:
    """Recompute and store the portions of `dish_ids` (all dishes when None); commits.

    Two transactions: the first resolves ids and creates missing rows; the second opens with
    `SELECT ... FOR UPDATE` on those rows, so its stock read starts after every transaction
    committed before the lock was granted. Overlapping recomputes queue on the row locks and
    the last writer always sees the newest stock, so an older result never wins.
    """
    if dish_ids is None:
        ids = {int(d) for (d,) in await session.execute(select(Dish.id))}
    else:
        ids = set(dish_ids)
    if not ids:
        await session.commit()
        return []
    try:
        await _ensure_rows(session, ids)
        await session.commit()
    except IntegrityError:
        # Another recompute created some of the rows first; they exist now either way.
        await session.rollback()
        await _ensure_rows(session, ids)
        await session.commit()

    rows = list(
        (
            await session.execute(
                select(DishPortion)
                .where(DishPortion.dish_id.in_(ids))
                .order_by(DishPortion.dish_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    counts = await reservations.portions_or_none_for_dishes(session, [row.dish_id for row in rows])
    now = clock_now()
    # PhienBan orders every visible change, so the screen can drop any reply that is not newer.
    bump = set(edited)
    for row in rows:
        fresh = counts.get(row.dish_id)
        if row.portions != fresh or row.version == 0 or row.dish_id in bump:
            row.portions = fresh
            row.version = int(row.version) + 1
            row.computed_at = now
    views = await _views(session, rows)
    await session.commit()
    return views


async def recompute_changes(session: AsyncSession, changes: Changes) -> list[PortionView]:
    if not changes:
        return []
    dish_ids, edited = await _affected_dishes(session, changes)
    return await recompute(session, dish_ids, edited=edited)


@contextlib.asynccontextmanager
async def _own_session(session: AsyncSession) -> AsyncIterator[AsyncSession]:
    """A separate session on the request's engine.

    A failed recompute rolls back only this session, so the caller's objects (a just
    committed hold, the dishes of a menu page) stay loaded instead of being expired.
    """
    own = AsyncSession(bind=session.bind, expire_on_commit=False)
    try:
        yield own
    finally:
        await own.close()


async def recompute_isolated(session: AsyncSession, dish_ids: Iterable[int]) -> None:
    async with _own_session(session) as own:
        await recompute(own, dish_ids)


async def commit_and_recompute(session: AsyncSession) -> list[PortionView]:
    """Commit a hold change and return the fresh counts of the dishes it affected."""
    changes = await take_changes(session)
    await session.commit()
    try:
        async with _own_session(session) as own:
            return await recompute_changes(own, changes)
    except Exception:
        # The hold itself is committed; the worker repairs the stored counts.
        logger.exception("Could not refresh dish portions after a hold change")
        _enqueue(changes)
        return []


async def read_all(session: AsyncSession) -> list[PortionView]:
    """The order screen's periodic read: stored values only, one query."""
    rows = (
        await session.execute(
            select(Dish, DishPortion)
            .outerjoin(DishPortion, DishPortion.dish_id == Dish.id)
            .where(Dish.is_deleted.is_(False))
            .order_by(Dish.id)
        )
    ).all()
    return [
        PortionView(
            dish_id=dish.id,
            portions=None if portion is None else portion.portions,
            status=display_status(dish, None if portion is None else portion.portions),
            version=0 if portion is None else int(portion.version),
        )
        for dish, portion in rows
    ]


async def stored_for(session: AsyncSession, dish_ids: list[int]) -> dict[int, DishPortion]:
    if not dish_ids:
        return {}
    rows = await session.execute(
        select(DishPortion)
        .where(DishPortion.dish_id.in_(dish_ids))
        .execution_options(populate_existing=True)
    )
    return {row.dish_id: row for row in rows.scalars()}


# --- background worker ----------------------------------------------------------------


@dataclass
class _Clock:
    business_day: date | None = None
    calendar_day: date | None = None
    last_full: datetime | None = None


async def _promote_all_due_versions(session: AsyncSession) -> None:
    from app.modules.catalog.versions import promote_due_versions_for

    await promote_due_versions_for(
        session,
        None,
        business_date.business_date_of(business_date.now()),
    )
    await session.commit()


async def tick(
    factory: async_sessionmaker[AsyncSession],
    clock: _Clock,
    *,
    full_every_seconds: int,
) -> None:
    """One periodic pass: expire holds, follow a new day, and repair now and then."""
    now = business_date.now()
    async with factory() as session:
        await reservations.expire_due_holds(session)
        await session.commit()
    day = business_date.business_date_of(now)
    full = (
        clock.last_full is None
        or day != clock.business_day
        or now.date() != clock.calendar_day
        or (now - clock.last_full).total_seconds() >= full_every_seconds
    )
    if full:
        async with factory() as session:
            await _promote_all_due_versions(session)
            await recompute(session)
        clock.business_day, clock.calendar_day, clock.last_full = day, now.date(), now


async def recompute_queued(session: AsyncSession) -> None:
    """Read-your-writes for the menu reads: settle this process's queue before reading.

    The worker normally empties the queue within milliseconds, so this costs nothing then.
    """
    changes = _drain_queue()
    if not changes:
        return
    try:
        async with _own_session(session) as own:
            await recompute_changes(own, changes)
    except Exception:
        logger.exception("Could not refresh queued dish portions")
        _enqueue(changes)


async def drain(factory: async_sessionmaker[AsyncSession]) -> None:
    changes = _drain_queue()
    if not changes:
        return
    try:
        async with factory() as session:
            await recompute_changes(session, changes)
    except Exception:
        _enqueue(changes)
        raise


async def run_worker(
    factory: async_sessionmaker[AsyncSession],
    *,
    interval_seconds: float,
    full_every_seconds: int,
) -> None:
    global _wakeup
    _wakeup = asyncio.Event()
    clock = _Clock()
    loop = asyncio.get_running_loop()
    # Start "overdue" so the first pass is a full recompute (after a migration or restart).
    last_tick = loop.time() - interval_seconds
    while True:
        failed = False
        try:
            if loop.time() - last_tick >= interval_seconds:
                last_tick = loop.time()
                await tick(factory, clock, full_every_seconds=full_every_seconds)
            await drain(factory)
        except Exception:
            failed = True
            logger.exception("Could not refresh dish portions")
        _wakeup.clear()
        if _queued and not failed:
            continue
        # A failed pass waits for the next tick instead of retrying in a tight loop.
        remaining = interval_seconds - (loop.time() - last_tick)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(_wakeup.wait(), timeout=max(remaining, 0.1))
