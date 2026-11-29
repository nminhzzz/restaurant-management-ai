"""Kitchen queue (handoff 2026-11-29): sent lines the kitchen still has to cook or hand over.

The queue is filtered by line status only, so a paid order, a released table or a newer
order on the same table never hides a dish that was sent and is not finished yet.
"""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.catalog.models import DiningTable, Dish
from app.modules.sales.models import Order, OrderLine
from app.modules.sales.orders import KITCHEN_ACTIVE_STATUSES

QUEUE_LIMIT = 50


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


async def kitchen_queue(session: AsyncSession, limit: int = QUEUE_LIMIT) -> list[dict[str, Any]]:
    oldest = func.min(OrderLine.added_at)
    pending = (
        await session.execute(
            select(OrderLine.order_id, oldest)
            .where(OrderLine.status.in_(KITCHEN_ACTIVE_STATUSES))
            .group_by(OrderLine.order_id)
            .order_by(oldest, OrderLine.order_id)
            .limit(limit)
        )
    ).all()
    if not pending:
        return []
    order_ids = [order_id for order_id, _ in pending]

    found = {
        order.id: order
        for order in (await session.execute(select(Order).where(Order.id.in_(order_ids))))
        .scalars()
        .all()
    }
    # Every line of the order is returned, finished and cancelled ones included, so the
    # kitchen can check what was already handed over.
    lines = list(
        (
            await session.execute(
                select(OrderLine)
                .where(OrderLine.order_id.in_(order_ids))
                .order_by(OrderLine.added_at, OrderLine.id)
            )
        )
        .scalars()
        .all()
    )
    dish_names = dict(
        (
            await session.execute(
                select(Dish.id, Dish.name).where(Dish.id.in_({line.dish_id for line in lines}))
            )
        )
        .tuples()
        .all()
    )
    table_ids = {o.table_id for o in found.values() if o.table_id is not None}
    table_names = (
        dict(
            (
                await session.execute(
                    select(DiningTable.id, DiningTable.name).where(DiningTable.id.in_(table_ids))
                )
            )
            .tuples()
            .all()
        )
        if table_ids
        else {}
    )

    by_order: dict[int, list[dict[str, Any]]] = {order_id: [] for order_id in order_ids}
    for line in lines:
        by_order[line.order_id].append(
            {
                "MaChiTietOrder": line.id,
                "MaMon": line.dish_id,
                "TenMon": dish_names.get(line.dish_id),
                "SoLuong": line.quantity,
                "GhiChu": line.note,
                "ThoiDiemGui": _iso(line.added_at),
                "TrangThai": line.status,
            }
        )

    return [
        {
            "MaOrder": order.id,
            "MaOrderHienThi": order.display_code,
            "MaBan": order.table_id,
            "TenBan": table_names.get(order.table_id) if order.table_id is not None else None,
            "LoaiDon": order.order_type,
            "TrangThaiOrder": order.status,
            "GuiLuc": _iso(first_sent),
            "lines": by_order[order_id],
        }
        for order_id, first_sent in pending
        if (order := found.get(order_id)) is not None
    ]
