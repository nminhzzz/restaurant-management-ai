"""Ingredient holds for an in-progress selection (FR-SALE-01/05/08, FR-INV-10/11).

A hold only reserves lot quantities; it never writes `GIAO_DICH_KHO`. The stock is
deducted exactly once when the hold is sent and converted into an ORDER line.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BusinessRuleError, NotFoundError
from app.modules.catalog.models import DiningTable, Ingredient, Recipe, RecipeItem
from app.modules.catalog.service import ensure_dish_sellable
from app.modules.catalog.versions import active_price_version, active_recipe, recipe_items
from app.modules.inventory.costing import current_unit_cost, movement_value
from app.modules.inventory.lot_status import sync_lot_status
from app.modules.inventory.models import IngredientLot, StockMovement
from app.modules.inventory.stock import ensure_no_open_stocktake, lock_stock_operations
from app.modules.sales.models import Order, Reservation, ReservationDetail
from app.modules.settings.service import get_config
from app.shared import business_date
from app.shared.enums import LotStatus, StockMovementType, VersionStatus

HOLD_ACTIVE = "Đang giữ"
HOLD_SENT = "Đã gửi"
HOLD_RELEASED = "Đã giải phóng"
HOLD_EXPIRED = "Hết hạn"
HOLD_STATUSES = (HOLD_ACTIVE, HOLD_SENT, HOLD_RELEASED, HOLD_EXPIRED)


def _now() -> datetime:
    return business_date.now().replace(tzinfo=None)


def _business_date() -> date:
    return business_date.business_date_of(business_date.now())


async def _hold_minutes(session: AsyncSession) -> int:
    try:
        return int((await get_config(session)).hold_minutes)
    except Exception:
        return 5


async def _active_holds_by_lot(
    session: AsyncSession, lot_ids: list[int], now: datetime, *, lock: bool = False
) -> dict[int, Decimal]:
    if not lot_ids:
        return {}
    statement = (
        select(ReservationDetail.lot_id, ReservationDetail.quantity)
        .join(Reservation, Reservation.id == ReservationDetail.reservation_id)
        .where(
            ReservationDetail.lot_id.in_(lot_ids),
            Reservation.status == HOLD_ACTIVE,
            Reservation.expires_at > now,
        )
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    rows = await session.execute(statement)
    quantities: dict[int, Decimal] = {}
    for lot_id, quantity in rows:
        quantities[lot_id] = quantities.get(lot_id, Decimal(0)) + Decimal(str(quantity))
    return quantities


async def _lock_ingredients(
    session: AsyncSession, ingredient_ids: list[int]
) -> dict[int, Ingredient]:
    ids = sorted(set(ingredient_ids))
    if not ids:
        return {}
    result = await session.execute(
        select(Ingredient)
        .where(Ingredient.id.in_(ids))
        .order_by(Ingredient.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    return {ingredient.id: ingredient for ingredient in result.scalars()}


async def _eligible_lots(
    session: AsyncSession, ingredient_id: int, now: datetime, *, lock: bool = True
):
    today = now.date()
    statement = (
        select(IngredientLot)
        .where(
            IngredientLot.ingredient_id == ingredient_id,
            IngredientLot.quantity_remaining > 0,
            IngredientLot.status.not_in((LotStatus.HET_HAN.value, LotStatus.DA_HUY.value)),
            or_(
                IngredientLot.expiry_date.is_(None),
                IngredientLot.expiry_date >= today,
            ),
        )
        .order_by(IngredientLot.received_at.asc(), IngredientLot.id.asc())
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return list((await session.execute(statement)).scalars().all())


async def _allocate(
    session: AsyncSession, ingredient_id: int, need: Decimal, now: datetime
) -> list[tuple[IngredientLot, Decimal]]:
    lots = await _eligible_lots(session, ingredient_id, now)
    held = await _active_holds_by_lot(session, [lot.id for lot in lots], now, lock=True)
    allocations: list[tuple[IngredientLot, Decimal]] = []
    remaining = need
    for lot in lots:
        if remaining <= 0:
            break
        available = Decimal(str(lot.quantity_remaining)) - held.get(lot.id, Decimal(0))
        if available <= 0:
            continue
        take = min(available, remaining)
        allocations.append((lot, take))
        remaining -= take
    if remaining > 0:
        raise _InsufficientStock("Không đủ tồn kho khả dụng.")
    return allocations


class _InsufficientStock(BusinessRuleError):
    pass


async def _allocate_recipe(
    session: AsyncSession, dish_id: int, items: list, quantity: int, now: datetime
) -> list[tuple[IngredientLot, Decimal]]:
    """Lots for `quantity` portions; a shortage names the dish and how many portions lack."""
    allocations: list[tuple[IngredientLot, Decimal]] = []
    try:
        for item in items:
            allocations.extend(
                await _allocate(
                    session, item.ingredient_id, Decimal(str(item.quantity)) * quantity, now
                )
            )
    except _InsufficientStock:
        from app.modules.catalog.models import Dish

        name = await session.scalar(select(Dish.name).where(Dish.id == dish_id))
        available = min(await available_portions(session, dish_id, now), quantity - 1)
        raise BusinessRuleError(
            f"Không đủ nguyên liệu cho món {name}: cần {quantity} suất, "
            f"chỉ còn đủ {available} suất (thiếu {quantity - available} suất)."
        ) from None
    return allocations


def _expiry_for(now: datetime, minutes: int, lots: list[IngredientLot]) -> datetime:
    expires = now + timedelta(minutes=minutes)
    lot_expiries = [lot.expiry_date for lot in lots if lot.expiry_date is not None]
    if lot_expiries:
        earliest = min(lot_expiries)
        capped = datetime.combine(earliest, time(23, 59, 59))
        if capped < expires:
            expires = capped
    if expires <= now:
        raise BusinessRuleError("Lô nguyên liệu đã hết hạn sử dụng.")
    return expires


async def _add_details(
    session: AsyncSession,
    reservation: Reservation,
    allocations: list[tuple[IngredientLot, Decimal]],
) -> None:
    existing = {
        detail.lot_id: detail
        for detail in (
            await session.execute(
                select(ReservationDetail).where(ReservationDetail.reservation_id == reservation.id)
            )
        )
        .scalars()
        .all()
    }
    for lot, quantity in allocations:
        detail = existing.get(lot.id)
        if detail is None:
            session.add(
                ReservationDetail(
                    reservation_id=reservation.id,
                    lot_id=lot.id,
                    quantity=quantity,
                )
            )
        else:
            detail.quantity = Decimal(str(detail.quantity)) + quantity


TABLE_CHANGED = "Bàn đã thay đổi. Vui lòng tải lại sơ đồ bàn."


async def ensure_reorder_target(
    session: AsyncSession, table: DiningTable, paid_order_id: int
) -> None:
    """Handoff 2026-11-29: a new order may follow a paid one while the guests stay seated.

    Only while the table is still serving exactly that paid order: not released, and no
    newer order has taken it over. Orders awaiting verification or closed unpaid are not
    "Đã thanh toán" and keep their own flow.
    """
    paid = await session.get(Order, paid_order_id)
    if (
        table.is_deleted
        or table.status != "Đang phục vụ"
        or table.current_order_id != paid_order_id
        or paid is None
        or paid.status != "Đã thanh toán"
        or paid.table_id != table.id
    ):
        raise BusinessRuleError(TABLE_CHANGED)


async def create_hold(
    session: AsyncSession,
    *,
    user_id: int,
    selection_code: str | None,
    table_id: int | None,
    dish_id: int,
    quantity: int,
    note: str | None = None,
    order_id: int | None = None,
    paid_order_id: int | None = None,
) -> Reservation:
    if quantity <= 0:
        raise BusinessRuleError("Số lượng phải lớn hơn 0.")
    await ensure_no_open_stocktake(session)
    await ensure_dish_sellable(session, dish_id)
    now = _now()
    bd = _business_date()
    price = await active_price_version(session, dish_id, bd)
    if price is None:
        raise BusinessRuleError("Món chưa có giá.")
    recipe = await active_recipe(session, dish_id, bd)
    if recipe is None:
        raise BusinessRuleError("Món chưa có công thức hiệu lực.")
    items = await recipe_items(session, recipe.id)
    await _lock_ingredients(session, [item.ingredient_id for item in items])

    if order_id is not None:
        order = await session.get(Order, order_id)
        if order is None or order.status != "Đang mở":
            raise BusinessRuleError("Order không còn mở.")
        if order.table_id != table_id:
            raise BusinessRuleError("Lượt giữ chỗ khác bàn của order.")
        if order.table_id is not None:
            # FR-SALE-06: once the party left the table nothing can be added, so nothing
            # may be held for it either.
            table = await session.get(DiningTable, order.table_id)
            if table is None or table.current_order_id != order.id:
                raise BusinessRuleError("Order đã được giải phóng khỏi bàn, không thể gọi thêm.")
    elif table_id is not None:
        table = await session.get(DiningTable, table_id)
        if table is None or table.is_deleted:
            raise BusinessRuleError("Bàn không tồn tại.")
        if paid_order_id is not None:
            # The hold belongs to the new cart, not to the paid order.
            await ensure_reorder_target(session, table, paid_order_id)
        elif table.status != "Trống" or table.current_order_id is not None:
            raise BusinessRuleError("Bàn đang phục vụ.")

    allocations = await _allocate_recipe(session, dish_id, items, quantity, now)

    code = selection_code or uuid4().hex
    if len(code) > 36:
        raise BusinessRuleError("Mã lượt chọn tối đa 36 ký tự.")
    reservation = Reservation(
        selection_code=code,
        user_id=user_id,
        table_id=table_id,
        order_id=order_id,
        dish_id=dish_id,
        recipe_id=recipe.id,
        price_version_id=price.id,
        quantity=quantity,
        note=note,
        expires_at=_expiry_for(now, await _hold_minutes(session), [lot for lot, _ in allocations]),
        status=HOLD_ACTIVE,
    )
    session.add(reservation)
    await session.flush()
    await _add_details(session, reservation, allocations)
    await session.flush()
    return reservation


async def _lock_owned_hold(
    session: AsyncSession, hold_id: int, user_id: int
) -> tuple[Reservation, set[int]]:
    await lock_stock_operations(session)
    # Lock ingredient rows before an existing reservation, matching create_hold
    # and manual write-offs. Metadata here is advisory; validate after the lock.
    dish_id = await session.scalar(
        select(Reservation.dish_id).where(Reservation.id == hold_id, Reservation.user_id == user_id)
    )
    if dish_id is None:
        raise NotFoundError("Không tìm thấy lượt giữ chỗ.")
    ingredient_ids = list(
        await session.scalars(
            select(RecipeItem.ingredient_id)
            .join(Recipe, Recipe.id == RecipeItem.recipe_id)
            .where(Recipe.dish_id == dish_id)
        )
    )
    locked = await _lock_ingredients(session, ingredient_ids)
    reservation = await session.scalar(
        select(Reservation)
        .where(Reservation.id == hold_id, Reservation.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if reservation is None:
        raise NotFoundError("Không tìm thấy lượt giữ chỗ.")
    if reservation.recipe_id is not None:
        current_ids = set(
            await session.scalars(
                select(RecipeItem.ingredient_id)
                .where(RecipeItem.recipe_id == reservation.recipe_id)
                .with_for_update()
            )
        )
        if not current_ids.issubset(locked):
            raise BusinessRuleError("Công thức đã thay đổi trong lúc gửi, vui lòng thử lại.")
    return reservation, set(locked)


async def _owned_active(session: AsyncSession, hold_id: int, user_id: int) -> Reservation:
    reservation, _locked_ids = await _lock_owned_hold(session, hold_id, user_id)
    if reservation.status != HOLD_ACTIVE:
        raise BusinessRuleError("Lượt giữ chỗ không còn hiệu lực.")
    if reservation.expires_at <= _now():
        reservation.status = HOLD_EXPIRED
        await session.flush()
        raise BusinessRuleError("Lượt giữ chỗ đã hết hạn.")
    return reservation


async def _line_label(session: AsyncSession, reservation: Reservation) -> str:
    """'Món X (n suất)': which line of the submission to look at again (FR-SALE-06)."""
    from app.modules.catalog.models import Dish

    name = await session.scalar(select(Dish.name).where(Dish.id == reservation.dish_id))
    return f"Món {name} ({reservation.quantity} suất)"


async def get_hold_for_submit(
    session: AsyncSession,
    hold_id: int,
    user_id: int,
    *,
    confirm_expired: bool = False,
    expected_order_id: int | None = None,
) -> Reservation:
    """FR-SALE-05: an expired hold is re-checked at submit and never renewed silently.

    A hold is bound to the selection that created it. A new order may only consume a
    hold that is not attached to an order yet; adding to an existing order must use a
    hold created for that order. This stops a takeaway hold from one order being
    replayed on another takeaway order of the same cashier (both have no table).
    """
    reservation, locked_ids = await _lock_owned_hold(session, hold_id, user_id)
    if reservation.status not in (HOLD_ACTIVE, HOLD_EXPIRED):
        raise BusinessRuleError(
            f"{await _line_label(session, reservation)}: lượt giữ chỗ không còn hiệu lực, "
            "hãy kiểm tra lại dòng này."
        )
    if expected_order_id is None:
        if reservation.order_id is not None:
            raise BusinessRuleError("Lượt giữ chỗ đã thuộc một order khác.")
    elif reservation.order_id != expected_order_id:
        raise BusinessRuleError("Lượt giữ chỗ không thuộc order này.")
    now = _now()
    expired = reservation.status == HOLD_EXPIRED or reservation.expires_at <= now
    today = _business_date()
    price = await active_price_version(session, reservation.dish_id, today)
    recipe = await active_recipe(session, reservation.dish_id, today)
    changed = (
        price is None
        or recipe is None
        or price.id != reservation.price_version_id
        or recipe.id != reservation.recipe_id
    )
    if not expired and not changed:
        return reservation
    if not confirm_expired:
        reason = "Giá hoặc công thức món đã thay đổi." if changed else "Lượt giữ chỗ đã hết hạn."
        raise BusinessRuleError(
            f"{await _line_label(session, reservation)}: {reason} "
            "Xác nhận dùng giá và định lượng hiện tại để gửi món."
        )
    await ensure_no_open_stocktake(session)
    await ensure_dish_sellable(session, reservation.dish_id)
    if price is None or recipe is None:
        raise BusinessRuleError("Món chưa có giá hoặc công thức hiệu lực.")
    items = await recipe_items(session, recipe.id)
    if not {item.ingredient_id for item in items}.issubset(locked_ids):
        raise BusinessRuleError("Công thức đã thay đổi trong lúc gửi, vui lòng thử lại.")
    # Expired allocations promise nothing. Rebuild them against stock still free
    # after every other active selection, using today's confirmed price/recipe.
    async with session.begin_nested():
        reservation.status = HOLD_EXPIRED
        await session.execute(
            delete(ReservationDetail).where(ReservationDetail.reservation_id == reservation.id)
        )
        await session.flush()
        allocations = await _allocate_recipe(
            session, reservation.dish_id, items, int(reservation.quantity), now
        )
        await _add_details(session, reservation, allocations)
        reservation.price_version_id = price.id
        reservation.recipe_id = recipe.id
        reservation.expires_at = _expiry_for(now, 1, [lot for lot, _ in allocations])
        reservation.status = HOLD_ACTIVE
    await session.flush()
    return reservation


async def update_hold(
    session: AsyncSession, *, hold_id: int, user_id: int, quantity: int
) -> Reservation:
    if quantity <= 0:
        raise BusinessRuleError("Số lượng phải lớn hơn 0.")
    await ensure_no_open_stocktake(session)
    reservation = await _owned_active(session, hold_id, user_id)
    await ensure_dish_sellable(session, reservation.dish_id, stock_held=True)
    current = int(reservation.quantity)
    if quantity == current:
        return reservation
    if reservation.recipe_id is None:
        raise BusinessRuleError("Món chưa có công thức hiệu lực.")

    items = await recipe_items(session, reservation.recipe_id)
    await _lock_ingredients(session, [item.ingredient_id for item in items])
    # Re-allocate the whole line: release the old details first so the new
    # quantity is checked against the lots (including the quantity being replaced).
    await session.execute(
        delete(ReservationDetail).where(ReservationDetail.reservation_id == reservation.id)
    )
    await session.flush()
    now = _now()
    allocations = await _allocate_recipe(session, reservation.dish_id, items, quantity, now)
    await _add_details(session, reservation, allocations)
    refreshed_expiry = _expiry_for(
        now, await _hold_minutes(session), [lot for lot, _ in allocations]
    )
    # FR-SALE-08: only an increase renews the deadline; a decrease keeps (or shortens) it.
    reservation.expires_at = (
        refreshed_expiry if quantity > current else min(reservation.expires_at, refreshed_expiry)
    )
    reservation.quantity = quantity
    await session.flush()
    return reservation


async def update_hold_note(
    session: AsyncSession, *, hold_id: int, user_id: int, note: str | None
) -> Reservation:
    """FR-SALE-08: a note changes nothing about the stock, so the deadline stays as it is."""
    reservation = await _owned_active(session, hold_id, user_id)
    reservation.note = (note or "").strip() or None
    await session.flush()
    return reservation


async def release_hold(session: AsyncSession, *, hold_id: int, user_id: int) -> Reservation:
    reservation, _locked_ids = await _lock_owned_hold(session, hold_id, user_id)
    if reservation.status not in (HOLD_ACTIVE, HOLD_EXPIRED):
        raise BusinessRuleError("Lượt giữ chỗ không còn hiệu lực.")
    reservation.status = HOLD_RELEASED
    await session.execute(
        delete(ReservationDetail).where(ReservationDetail.reservation_id == reservation.id)
    )
    await session.flush()
    return reservation


async def release_selection(
    session: AsyncSession,
    *,
    user_id: int,
    selection_code: str | None = None,
    order_id: int | None = None,
) -> int:
    """Drop every unsent hold of one selection, returning the count released.

    Used by the "Hủy lượt chọn" action. Only reservations owned by the caller and
    not yet sent are touched, so lines already sent to the kitchen stay intact.
    """
    if selection_code is None and order_id is None:
        raise BusinessRuleError("Cần mã lượt chọn hoặc order để hủy.")
    conditions = [
        Reservation.user_id == user_id,
        Reservation.status.in_((HOLD_ACTIVE, HOLD_EXPIRED)),
    ]
    if selection_code is not None:
        conditions.append(Reservation.selection_code == selection_code)
    if order_id is not None:
        conditions.append(Reservation.order_id == order_id)
    rows = list((await session.execute(select(Reservation).where(*conditions))).scalars().all())
    for reservation in rows:
        reservation.status = HOLD_RELEASED
        await session.execute(
            delete(ReservationDetail).where(ReservationDetail.reservation_id == reservation.id)
        )
    if rows:
        await session.flush()
    return len(rows)


async def release_active_holds(
    session: AsyncSession,
    *,
    order_id: int | None = None,
    table_id: int | None = None,
    unsent_only: bool = False,
) -> int:
    """FR-CAT-18/FR-SALE-13: leaving an order/table must not keep stock reserved.

    `unsent_only` targets carts for a new order on the table (no order yet), such as one
    started after payment (handoff 2026-11-29).
    """
    conditions = [Reservation.status == HOLD_ACTIVE]
    if unsent_only:
        conditions.append(Reservation.order_id.is_(None))
    elif order_id is not None:
        conditions.append(Reservation.order_id == order_id)
    if table_id is not None:
        conditions.append(Reservation.table_id == table_id)
    if len(conditions) == 1:
        return 0
    rows = list((await session.execute(select(Reservation).where(*conditions))).scalars().all())
    for reservation in rows:
        reservation.status = HOLD_RELEASED
        await session.execute(
            delete(ReservationDetail).where(ReservationDetail.reservation_id == reservation.id)
        )
    if rows:
        await session.flush()
    return len(rows)


async def expire_due_holds(session: AsyncSession) -> int:
    now = _now()
    rows = list(
        (
            await session.execute(
                select(Reservation).where(
                    Reservation.status == HOLD_ACTIVE,
                    Reservation.expires_at <= now,
                )
            )
        )
        .scalars()
        .all()
    )
    for reservation in rows:
        reservation.status = HOLD_EXPIRED
    if rows:
        await session.flush()
    return len(rows)


async def list_holds(
    session: AsyncSession,
    *,
    user_id: int,
    selection_code: str | None = None,
    order_id: int | None = None,
    include_expired: bool = False,
) -> list[Reservation]:
    """Active holds for a selection; expired ones are included when reopening a cart."""
    await expire_due_holds(session)
    statuses = (HOLD_ACTIVE, HOLD_EXPIRED) if include_expired else (HOLD_ACTIVE,)
    query = select(Reservation).where(
        Reservation.user_id == user_id,
        Reservation.status.in_(statuses),
    )
    if not include_expired:
        query = query.where(Reservation.expires_at > _now())
    if selection_code:
        query = query.where(Reservation.selection_code == selection_code)
    if order_id is not None:
        query = query.where(Reservation.order_id == order_id)
    return list((await session.execute(query.order_by(Reservation.id.asc()))).scalars().all())


async def get_active_hold(session: AsyncSession, hold_id: int, user_id: int) -> Reservation:
    return await _owned_active(session, hold_id, user_id)


async def consume_hold(
    session: AsyncSession,
    reservation: Reservation,
    *,
    order_line_id: int,
    business_date_value: date,
    actor_id: int | None,
) -> None:
    """Convert a hold into stock consumption exactly once (FR-SALE-03, FR-INV-03)."""
    if reservation.status != HOLD_ACTIVE:
        raise BusinessRuleError(
            f"{await _line_label(session, reservation)}: lượt giữ chỗ không còn hiệu lực, "
            "hãy kiểm tra lại dòng này."
        )
    await ensure_no_open_stocktake(session)
    # FR-INV-10: this hold owns its stock, so "no stock left for anyone else" is no refusal.
    dish = await ensure_dish_sellable(session, reservation.dish_id, stock_held=True)
    today = _business_date()
    current_price = await active_price_version(session, reservation.dish_id, today)
    if current_price is not None and current_price.id != reservation.price_version_id:
        raise BusinessRuleError(
            f"Giá món đã thay đổi thành {current_price.price}; vui lòng chọn lại món."
        )
    current_recipe = await active_recipe(session, reservation.dish_id, today)
    if current_recipe is not None and current_recipe.id != reservation.recipe_id:
        raise BusinessRuleError("Công thức món đã thay đổi; vui lòng chọn lại món.")
    details = list(
        (
            await session.execute(
                select(ReservationDetail)
                .where(ReservationDetail.reservation_id == reservation.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    locked_ingredients = await _lock_ingredients(
        session,
        [item.ingredient_id for item in await recipe_items(session, reservation.recipe_id)]
        if reservation.recipe_id is not None
        else [],
    )
    unit_costs: dict[int, Decimal | None] = {}
    for detail in details:
        lot = (
            await session.execute(
                select(IngredientLot)
                .where(IngredientLot.id == detail.lot_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if (
            lot is None
            or Decimal(str(lot.quantity_remaining)) < Decimal(str(detail.quantity))
            or (lot.expiry_date is not None and lot.expiry_date < today)
        ):
            # FR-SALE-06: the whole submission is refused; say which line to look at again.
            raise BusinessRuleError(
                f"Món {dish.name} ({reservation.quantity} suất): lô đang giữ không còn đủ "
                "số lượng hoặc đã hết hạn, hãy kiểm tra lại dòng này."
            )
        ingredient = locked_ingredients.get(lot.ingredient_id)
        if ingredient is None:
            raise BusinessRuleError("Nguyên liệu không tồn tại.")
        quantity = Decimal(str(detail.quantity))
        lot.quantity_remaining = Decimal(str(lot.quantity_remaining)) - quantity
        await sync_lot_status(session, lot)
        ingredient.stock_qty = Decimal(str(ingredient.stock_qty)) - quantity
        if ingredient.id not in unit_costs:
            unit_costs[ingredient.id] = await current_unit_cost(session, ingredient.id)
        session.add(
            StockMovement(
                ingredient_id=ingredient.id,
                lot_id=lot.id,
                kind=StockMovementType.TRU_TU_DONG,
                qty=-quantity,
                business_date=business_date_value,
                order_line_id=order_line_id,
                performed_by=actor_id,
                # FR-INV-03: valued at the unit cost in force when the dish is sent, once.
                value=movement_value(-quantity, unit_costs[ingredient.id]),
                balance_after=Decimal(str(ingredient.stock_qty)),
            )
        )
    reservation.status = HOLD_SENT
    reservation.order_line_id = order_line_id
    await session.flush()


async def available_quantity(
    session: AsyncSession,
    ingredient_id: int,
    now: datetime | None = None,
    *,
    lock: bool = True,
) -> Decimal:
    moment = now or _now()
    lots = await _eligible_lots(session, ingredient_id, moment, lock=lock)
    held = await _active_holds_by_lot(session, [lot.id for lot in lots], moment)
    return sum(
        (
            max(
                Decimal(0),
                Decimal(str(lot.quantity_remaining)) - held.get(lot.id, Decimal(0)),
            )
            for lot in lots
        ),
        Decimal(0),
    )


async def available_portions_for_dishes(
    session: AsyncSession, dish_ids: list[int], now: datetime | None = None
) -> dict[int, int]:
    """Batch the menu availability query: a handful of queries for the whole page."""
    counts = await portions_or_none_for_dishes(session, dish_ids, now)
    return {dish_id: count or 0 for dish_id, count in counts.items()}


async def portions_or_none_for_dishes(
    session: AsyncSession, dish_ids: list[int], now: datetime | None = None
) -> dict[int, int | None]:
    """Portions per dish; None for a dish without a recipe in force (never "short")."""
    if not dish_ids:
        return {}
    moment = now or _now()
    bd = _business_date()
    recipe_rows = (
        await session.execute(
            select(Recipe.dish_id, Recipe.id)
            .where(
                Recipe.dish_id.in_(dish_ids),
                Recipe.status == VersionStatus.HIEU_LUC.value,
                Recipe.business_date <= bd,
            )
            .order_by(Recipe.dish_id.asc(), Recipe.business_date.desc(), Recipe.id.desc())
        )
    ).all()
    recipes: dict[int, int] = {}
    for dish_id, recipe_id in recipe_rows:
        recipes.setdefault(int(dish_id), int(recipe_id))
    if not recipes:
        return {int(dish_id): None for dish_id in dish_ids}

    item_rows = (
        await session.execute(
            select(RecipeItem.recipe_id, RecipeItem.ingredient_id, RecipeItem.quantity).where(
                RecipeItem.recipe_id.in_(list(recipes.values()))
            )
        )
    ).all()
    by_recipe: dict[int, list[tuple[int, Decimal]]] = {}
    ingredient_ids: set[int] = set()
    for recipe_id, ingredient_id, quantity in item_rows:
        by_recipe.setdefault(int(recipe_id), []).append(
            (int(ingredient_id), Decimal(str(quantity)))
        )
        ingredient_ids.add(int(ingredient_id))

    if not ingredient_ids:
        return {int(dish_id): (0 if int(dish_id) in recipes else None) for dish_id in dish_ids}
    today = moment.date()
    lots = list(
        (
            await session.execute(
                select(IngredientLot)
                .where(
                    IngredientLot.ingredient_id.in_(list(ingredient_ids)),
                    IngredientLot.quantity_remaining > 0,
                    IngredientLot.status.not_in((LotStatus.HET_HAN.value, LotStatus.DA_HUY.value)),
                    or_(
                        IngredientLot.expiry_date.is_(None),
                        IngredientLot.expiry_date >= today,
                    ),
                )
                # A long-lived session must not count lots from its identity map.
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    held = await _active_holds_by_lot(session, [lot.id for lot in lots], moment)
    available: dict[int, Decimal] = {}
    for lot in lots:
        available[lot.ingredient_id] = available.get(lot.ingredient_id, Decimal(0)) + max(
            Decimal(0),
            Decimal(str(lot.quantity_remaining)) - held.get(lot.id, Decimal(0)),
        )

    result: dict[int, int | None] = {}
    for dish_id, recipe_id in recipes.items():
        portions: int | None = None
        for ingredient_id, quantity in by_recipe.get(recipe_id, []):
            if quantity <= 0:
                continue
            ingredient_portions = int(available.get(ingredient_id, Decimal(0)) // quantity)
            portions = (
                ingredient_portions if portions is None else min(portions, ingredient_portions)
            )
        result[dish_id] = max(portions or 0, 0)
    return {int(dish_id): result.get(int(dish_id)) for dish_id in dish_ids}


async def available_portions(
    session: AsyncSession, dish_id: int, now: datetime | None = None
) -> int:
    """How many portions can still be held from current stock (FR-SALE-01/04)."""
    return (await available_portions_for_dishes(session, [dish_id], now)).get(dish_id, 0)
