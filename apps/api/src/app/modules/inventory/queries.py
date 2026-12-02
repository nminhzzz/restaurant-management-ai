"""Read-only stock, lot and ledger projections (FR-INV-07/12)."""

from datetime import date, datetime, time, timedelta

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.catalog.models import Ingredient
from app.modules.inventory.costing import current_unit_costs, movement_value
from app.modules.inventory.lot_status import expiring_clause
from app.modules.inventory.models import (
    AverageCostHistory,
    GoodsReceiptLine,
    IngredientLot,
    StockMovement,
)
from app.modules.sales.models import Order, OrderLine, Reservation, ReservationDetail
from app.modules.settings.models import SystemConfig
from app.shared import business_date
from app.shared.enums import LotStatus


def _name_matches(search: str):
    safe = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return Ingredient.name.ilike(f"%{safe}%", escape="\\")


def _held_by_lot(moment):
    return (
        select(
            ReservationDetail.lot_id.label("lot_id"),
            func.sum(ReservationDetail.quantity).label("held"),
        )
        .join(Reservation, Reservation.id == ReservationDetail.reservation_id)
        .where(Reservation.status == "Đang giữ", Reservation.expires_at > moment)
        .group_by(ReservationDetail.lot_id)
        .subquery()
    )


def _lot_projection(moment, today):
    held = _held_by_lot(moment)
    eligible = or_(IngredientLot.expiry_date.is_(None), IngredientLot.expiry_date >= today)
    remaining = func.coalesce(IngredientLot.quantity_remaining, 0)
    held_qty = case((eligible, func.coalesce(held.c.held, 0)), else_=0)
    available = case((eligible & (remaining > held_qty), remaining - held_qty), else_=0)
    return held, eligible, remaining, held_qty, available


async def list_stock(
    session: AsyncSession,
    search: str | None = None,
    alerting: bool | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict], int]:
    moment = business_date.now()
    today = business_date.business_date_of(moment)
    config = (await session.execute(select(SystemConfig).limit(1))).scalar_one_or_none()
    default = config.default_stock_threshold if config else 10
    held, eligible, remaining, held_qty, available = _lot_projection(moment, today)
    lots = (
        select(
            IngredientLot.ingredient_id.label("ingredient_id"),
            func.sum(case((eligible, remaining), else_=0)).label("eligible"),
            func.sum(held_qty).label("held"),
            func.sum(available).label("available"),
            func.min(IngredientLot.expiry_date).label("nearest_expiry"),
            func.sum(case((IngredientLot.expiry_date < today, 1), else_=0)).label("expired"),
            func.sum(case((expiring_clause(today), 1), else_=0)).label("expiring"),
        )
        .outerjoin(held, held.c.lot_id == IngredientLot.id)
        .where(IngredientLot.quantity_remaining > 0)
        .group_by(IngredientLot.ingredient_id)
        .subquery()
    )
    threshold = case((Ingredient.min_stock.is_not(None), Ingredient.min_stock), else_=default)
    available_qty = func.coalesce(lots.c.available, 0)
    statement = (
        select(
            Ingredient,
            threshold,
            func.coalesce(lots.c.eligible, 0),
            func.coalesce(lots.c.held, 0),
            available_qty,
            lots.c.nearest_expiry,
            func.coalesce(lots.c.expired, 0),
            func.coalesce(lots.c.expiring, 0),
        )
        .outerjoin(lots, lots.c.ingredient_id == Ingredient.id)
        .where(Ingredient.is_deleted.is_(False))
    )
    if search:
        statement = statement.where(_name_matches(search))
    if alerting is not None:
        statement = statement.where(
            available_qty < threshold if alerting else available_qty >= threshold
        )
    total = int(
        (await session.execute(select(func.count()).select_from(statement.subquery()))).scalar_one()
    )
    rows = (
        await session.execute(
            statement.order_by(Ingredient.id).offset((page - 1) * page_size).limit(page_size)
        )
    ).all()
    unit_costs = await current_unit_costs(session, [row[0].id for row in rows])

    def stock_value(ingredient: Ingredient) -> float | None:
        value = movement_value(ingredient.stock_qty, unit_costs.get(ingredient.id))
        return None if value is None else float(value)

    return [
        {
            "MaNguyenLieu": ing.id,
            "TenNguyenLieu": ing.name,
            "DonViTinh": ing.unit,
            "SoLuongTon": float(ing.stock_qty),
            # FR-INV-12: None, never 0, while the ingredient has no unit cost.
            "DonGiaBinhQuan": float(unit_costs[ing.id]) if ing.id in unit_costs else None,
            "GiaTriTon": stock_value(ing),
            "SoLuongDuDieuKien": float(eligible_qty),
            "SoLuongGiu": float(held_qty),
            "SoLuongKhaDung": float(available_qty),
            "MucTonToiThieuApDung": float(threshold),
            "CanhBaoTonThap": available_qty < threshold,
            "HanSuDungGanNhat": expiry.isoformat() if expiry else None,
            "SoLoHetHan": int(expired),
            "SoLoSapHetHan": int(expiring),
            "CanhBaoHanSuDung": bool(expired or expiring),
            "ThoiDiemTinh": moment.isoformat(),
        }
        for ing, threshold, eligible_qty, held_qty, available_qty, expiry, expired, expiring in rows
    ], total


async def cost_history(
    session: AsyncSession, ingredient_id: int, page: int = 1, page_size: int = 20
) -> tuple[list[dict], int]:
    """FR-INV-12: each recalculation of the unit cost with the document that caused it."""
    total = int(
        await session.scalar(
            select(func.count())
            .select_from(AverageCostHistory)
            .where(AverageCostHistory.ingredient_id == ingredient_id)
        )
        or 0
    )
    rows = await session.execute(
        select(
            AverageCostHistory,
            StockMovement.kind,
            GoodsReceiptLine.receipt_id,
            Order.id,
            Order.display_code,
        )
        .outerjoin(StockMovement, StockMovement.id == AverageCostHistory.movement_id)
        .outerjoin(GoodsReceiptLine, GoodsReceiptLine.id == StockMovement.receipt_line_id)
        .outerjoin(OrderLine, OrderLine.id == StockMovement.order_line_id)
        .outerjoin(Order, Order.id == OrderLine.order_id)
        .where(AverageCostHistory.ingredient_id == ingredient_id)
        .order_by(AverageCostHistory.effective_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return [
        {
            "ThoiDiemHieuLuc": row.effective_at.isoformat(),
            "DonGiaBinhQuan": float(row.avg_cost),
            "SoLuongTon": float(row.stock_qty),
            "MaGiaoDichKho": row.movement_id,
            "ChungTu": _cost_document(kind, receipt_id, order_id, order_code),
        }
        for row, kind, receipt_id, order_id, order_code in rows
    ], total


def _cost_document(
    kind: str | None, receipt_id: int | None, order_id: int | None, order_code: str | None
) -> str:
    if kind is None:
        return "Sửa đơn giá phiếu nhập"
    if receipt_id is not None:
        action = "Hủy phiếu nhập" if kind == "Hủy nhập" else "Phiếu nhập"
        return f"{action} #{receipt_id}"
    if order_id is not None:
        return f"Hoàn kho order {order_code or f'#{order_id}'}"
    return kind


async def list_lots(
    session: AsyncSession,
    ingredient_id: int | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
    in_stock: bool = False,
    search: str | None = None,
    received_from: date | None = None,
    received_to: date | None = None,
    expiry_from: date | None = None,
    expiry_to: date | None = None,
    newest_first: bool = False,
) -> tuple[list[dict], int]:
    moment = business_date.now()
    today = business_date.business_date_of(moment)
    held, eligible, remaining, held_qty, available = _lot_projection(moment, today)
    state = case(
        (IngredientLot.status == LotStatus.DA_HUY.value, LotStatus.DA_HUY.value),
        (remaining <= 0, "Đã hết"),
        (~eligible, "Hết hạn"),
        (expiring_clause(today), "Sắp hết hạn"),
        else_="Còn hạn",
    )
    statement = select(IngredientLot, Ingredient.name, Ingredient.unit, held_qty, available, state)
    statement = statement.join(Ingredient, Ingredient.id == IngredientLot.ingredient_id)
    statement = statement.outerjoin(held, held.c.lot_id == IngredientLot.id)
    if ingredient_id is not None:
        statement = statement.where(IngredientLot.ingredient_id == ingredient_id)
    if status:
        statement = statement.where(state == status)
    if search:
        statement = statement.where(_name_matches(search))
    if received_from:
        statement = statement.where(
            IngredientLot.received_at >= datetime.combine(received_from, time.min)
        )
    if received_to:
        statement = statement.where(
            IngredientLot.received_at < datetime.combine(received_to + timedelta(days=1), time.min)
        )
    if expiry_from:
        statement = statement.where(IngredientLot.expiry_date >= expiry_from)
    if expiry_to:
        statement = statement.where(IngredientLot.expiry_date <= expiry_to)
    if in_stock:
        # The lots that make up the book stock (SoLuongTon): something left and not cancelled,
        # expired ones included, so a stocktake can reconcile them with the system quantity.
        statement = statement.where(remaining > 0, IngredientLot.status != LotStatus.DA_HUY.value)
    total = int(
        (await session.execute(select(func.count()).select_from(statement.subquery()))).scalar_one()
    )
    rows = (
        await session.execute(
            statement.order_by(
                *(
                    (IngredientLot.received_at.desc(), IngredientLot.id.desc())
                    if newest_first
                    else (IngredientLot.received_at, IngredientLot.id)
                )
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return [
        {
            "MaLoNguyenLieu": lot.id,
            "MaNguyenLieu": lot.ingredient_id,
            "TenNguyenLieu": name,
            "DonViTinh": unit,
            "MaChiTietNhap": lot.receipt_line_id,
            "NgayNhap": lot.received_at.isoformat(),
            "HanSuDung": lot.expiry_date.isoformat() if lot.expiry_date else None,
            "SoLuongConLai": float(lot.quantity_remaining),
            "SoLuongGiu": float(held_qty),
            "SoLuongKhaDung": float(available_qty),
            "TrangThai": state,
            "LoDieuChinhKiemKe": lot.is_adjustment,
            "ThoiDiemTinh": moment.isoformat(),
        }
        for lot, name, unit, held_qty, available_qty, state in rows
    ], total


async def list_movements(
    session: AsyncSession,
    ingredient_id: int | None = None,
    lot_id: int | None = None,
    order_line_id: int | None = None,
    kind: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    page_size: int = 20,
    search: str | None = None,
    receipt_id: int | None = None,
) -> tuple[list[dict], int]:
    statement = select(StockMovement, Ingredient.name, Ingredient.unit).join(
        Ingredient, Ingredient.id == StockMovement.ingredient_id
    )
    for value, column in [
        (ingredient_id, StockMovement.ingredient_id),
        (lot_id, StockMovement.lot_id),
        (order_line_id, StockMovement.order_line_id),
        (kind, StockMovement.kind),
    ]:
        if value is not None:
            statement = statement.where(column == value)
    if search:
        statement = statement.where(_name_matches(search))
    if receipt_id is not None:
        statement = statement.where(
            StockMovement.receipt_line_id.in_(
                select(GoodsReceiptLine.id).where(GoodsReceiptLine.receipt_id == receipt_id)
            )
        )
    if date_from:
        statement = statement.where(StockMovement.business_date >= date_from)
    if date_to:
        statement = statement.where(StockMovement.business_date <= date_to)
    total = int(
        (await session.execute(select(func.count()).select_from(statement.subquery()))).scalar_one()
    )
    rows = (
        await session.execute(
            statement.order_by(StockMovement.occurred_at.desc(), StockMovement.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return [
        {
            "MaGiaoDichKho": movement.id,
            "MaNguyenLieu": movement.ingredient_id,
            "TenNguyenLieu": name,
            "DonViTinh": unit,
            "MaLoNguyenLieu": movement.lot_id,
            "LoaiGiaoDich": movement.kind,
            "SoLuongThayDoi": float(movement.qty),
            "ThoiDiem": movement.occurred_at.isoformat(),
            "BusinessDate": movement.business_date.isoformat(),
            "MaChiTietNhap": movement.receipt_line_id,
            "MaChiTietOrder": movement.order_line_id,
            "MaChiTietXuat": movement.issue_line_id,
            "MaChiTietKiemKe": movement.stocktake_line_id,
            "NguoiThucHien": movement.performed_by,
        }
        for movement, name, unit in rows
    ], total
