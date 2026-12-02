"""Inventory router."""

from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.dependencies import Principal, require_roles
from app.core.errors import BusinessRuleError, NotFoundError
from app.modules.inventory import queries
from app.modules.inventory import service as svc
from app.modules.inventory.schemas import (
    CountIn,
    IssueCreate,
    IssueReject,
    ReceiptCreate,
    ReceiptUpdate,
)
from app.shared.roles import Role

router = APIRouter(prefix="/inventory", tags=["Inventory"])


@router.post("/receipts", status_code=201)
async def create_receipt(
    payload: ReceiptCreate,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    r = await svc.create_receipt(
        session,
        user.user_id,
        payload.supplier_id,
        payload.receipt_date,
        [ln.model_dump() for ln in payload.lines],
    )
    await session.commit()
    return {"MaPhieuNhap": r.id}


@router.get("/receipts/{receipt_id}")
async def get_receipt(
    receipt_id: int,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    """FR-INV-02: the edit form needs the original lines, not just the header."""
    from app.modules.catalog.models import Ingredient
    from app.modules.inventory.models import GoodsReceipt, GoodsReceiptLine

    receipt = await session.get(GoodsReceipt, receipt_id)
    if receipt is None:
        raise NotFoundError("Không tìm thấy phiếu nhập.")
    rows = (
        await session.execute(
            select(GoodsReceiptLine, Ingredient.name, Ingredient.unit)
            .join(Ingredient, Ingredient.id == GoodsReceiptLine.ingredient_id)
            .where(GoodsReceiptLine.receipt_id == receipt_id)
            .order_by(GoodsReceiptLine.id)
        )
    ).all()
    return {
        "MaPhieuNhap": receipt.id,
        "MaNhaCungCap": receipt.supplier_id,
        "NgayNhap": receipt.receipt_date.isoformat() if receipt.receipt_date else None,
        "TrangThai": receipt.status,
        "TongTien": float(receipt.total),
        "lines": [
            {
                "MaChiTietNhap": line.id,
                "MaNguyenLieu": line.ingredient_id,
                "TenNguyenLieu": name,
                "DonViTinh": unit,
                "SoLuong": float(line.quantity),
                "DonGia": float(line.unit_price),
            }
            for line, name, unit in rows
        ],
    }


@router.patch("/receipts/{receipt_id}")
async def update_receipt(
    receipt_id: int,
    payload: ReceiptUpdate,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    await svc.update_receipt(
        session,
        user.user_id,
        receipt_id,
        [ln.model_dump() for ln in payload.lines],
        payload.receipt_date,
    )
    await session.commit()
    return {"ok": True}


@router.delete("/receipts/{receipt_id}")
async def cancel_receipt(
    receipt_id: int,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    await svc.cancel_receipt(session, user.user_id, receipt_id)
    await session.commit()
    return {"ok": True}


@router.get("/receipts")
async def list_receipts(
    page: int = 1,
    page_size: int = 20,
    supplier_id: int | None = None,
    status: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    items, total = await svc.list_receipts(
        session,
        page=page,
        page_size=page_size,
        supplier_id=supplier_id,
        status=status,
        date_from=date_from,
        date_to=date_to,
    )
    return {
        "items": [
            {
                "MaPhieuNhap": x.id,
                "MaNhaCungCap": x.supplier_id,
                "NgayNhap": x.receipt_date.isoformat() if x.receipt_date else None,
                "TrangThai": x.status,
            }
            for x in items
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("/issues", status_code=201)
async def create_issue(
    payload: IssueCreate,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    iss = await svc.create_issue(
        session,
        user.user_id,
        payload.reason,
        [ln.model_dump() for ln in payload.lines],
        source=payload.source,
        stocktake_id=payload.stocktake_id,
    )
    await session.commit()
    return {"MaPhieuXuat": iss.id}


async def _user_name(session: AsyncSession, user_id: int | None) -> str | None:
    if user_id is None:
        return None
    from app.modules.settings.models import User

    return await session.scalar(select(User.full_name).where(User.id == user_id))


@router.post("/issues/propose-expired")
async def propose_expired_issue(
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    """Propose now what the schedule would: one voucher for the expired lots, waiting."""
    issue = await svc.propose_expiry_write_off(session)
    await session.commit()
    return {"MaPhieuXuat": issue.id if issue else None}


@router.post("/issues/{issue_id}/approve")
async def approve_issue(
    issue_id: int,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    """A manager or the kitchen posts a proposed write-off; the approver is recorded."""
    issue = await svc.approve_issue(session, issue_id, user.user_id)
    await session.commit()
    return {"MaPhieuXuat": issue.id, "TrangThai": issue.status}


@router.post("/issues/{issue_id}/reject")
async def reject_issue(
    issue_id: int,
    payload: IssueReject | None = None,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    issue = await svc.reject_issue(
        session, issue_id, user.user_id, payload.note if payload else None
    )
    await session.commit()
    return {"MaPhieuXuat": issue.id, "TrangThai": issue.status}


@router.post("/issues/preview")
async def preview_issue(
    payload: IssueCreate,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    """FR-INV-05: lots, quantities, what is left and the value, before anything is written."""
    if payload.source != "Nguyên liệu":
        raise BusinessRuleError("Bản xem trước này chỉ dành cho nguồn Nguyên liệu.")
    preview = await svc.preview_issue(
        session, payload.reason, [ln.model_dump() for ln in payload.lines]
    )

    def number(value: Decimal | None) -> float | None:
        return None if value is None else float(value)

    return {
        "lines": [
            {
                **line,
                "HanSuDung": line["HanSuDung"].isoformat() if line["HanSuDung"] else None,
                "SoLuongHuy": float(line["SoLuongHuy"]),
                "TonLoConLai": float(line["TonLoConLai"]),
                "GiaTri": number(line["GiaTri"]),
            }
            for line in preview["lines"]
        ],
        "TongGiaTri": number(preview["TongGiaTri"]),
        "LuotGiuBiGiaiPhong": [
            {**hold, "SoLuongGiu": float(hold["SoLuongGiu"])}
            for hold in preview["LuotGiuBiGiaiPhong"]
        ],
    }


@router.post("/stocktakes", status_code=201)
async def create_stocktake(
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    st = await svc.create_stocktake(session, user.user_id)
    await session.commit()
    return {"MaPhieuKiemKe": st.id}


@router.post("/stocktakes/{sid}/counts")
async def record_counts(
    sid: int,
    counts: list[CountIn],
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    await svc.record_counts(
        session,
        sid,
        [
            (
                c.ingredient_id,
                Decimal(str(c.actual_qty)),
                c.reason,
            )
            for c in counts
        ],
    )
    await session.commit()
    return {"ok": True}


@router.post("/stocktakes/{sid}/preview")
async def preview_stocktake(
    sid: int,
    counts: list[CountIn],
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    """Read-only: the counter checks stock before and after, then confirms or goes back."""
    rows = await svc.preview_stocktake(
        session, sid, [(c.ingredient_id, Decimal(str(c.actual_qty)), c.reason) for c in counts]
    )
    return {
        "MaPhieuKiemKe": sid,
        "items": [
            {
                **row,
                "TonTruocDieuChinh": float(row["TonTruocDieuChinh"]),
                "TonSauDieuChinh": float(row["TonSauDieuChinh"]),
                "ChenhLech": float(row["ChenhLech"]),
            }
            for row in rows
        ],
    }


@router.post("/stocktakes/{sid}/cancel")
async def cancel_stocktake(
    sid: int,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    await svc.cancel_stocktake(session, user.user_id, sid)
    await session.commit()
    return {"ok": True}


@router.post("/stocktakes/{sid}/confirm")
async def confirm_stocktake(
    sid: int,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    await svc.confirm_stocktake(session, user.user_id, sid)
    await session.commit()
    return {"ok": True}


@router.get("/stock")
async def list_stock(
    search: str | None = None,
    alerting: bool | None = None,
    page: int = 1,
    page_size: int = 50,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    items, total = await svc.list_stock(
        session, search=search, alerting=alerting, page=page, page_size=page_size
    )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/stock/{ingredient_id}/cost-history")
async def stock_cost_history(
    ingredient_id: int,
    page: int = 1,
    page_size: int = 20,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    """FR-INV-12: how the average unit cost of one ingredient moved, newest first."""
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    items, total = await queries.cost_history(
        session, ingredient_id, page=page, page_size=page_size
    )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/issues")
async def list_issues(
    page: int = 1,
    page_size: int = 20,
    reason: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    status: str | None = None,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    items, total = await svc.list_issues(
        session,
        page=page,
        page_size=page_size,
        reason=reason,
        date_from=date_from,
        date_to=date_to,
        status=status,
    )
    from app.modules.inventory.models import StockIssueLine

    totals: dict[int, tuple[float, int]] = {}
    if items:
        for issue_id, quantity, line_count in (
            await session.execute(
                select(
                    StockIssueLine.issue_id,
                    func.sum(StockIssueLine.quantity),
                    func.count(StockIssueLine.id),
                )
                .where(StockIssueLine.issue_id.in_([r.id for r in items]))
                .group_by(StockIssueLine.issue_id)
            )
        ).all():
            totals[issue_id] = (float(quantity or 0), int(line_count or 0))
    return {
        "items": [
            {
                "MaPhieuXuat": r.id,
                "LyDo": r.reason,
                "TrangThai": r.status,
                "NgayTao": r.created_at.isoformat() if r.created_at else None,
                "NguoiLap": r.created_by,
                "MaPhieuKiemKe": r.stocktake_id,
                "Nguon": r.source,
                "GhiChu": r.note,
                "NguoiDuyet": r.approved_by,
                "NgayDuyet": r.approved_at.isoformat() if r.approved_at else None,
                "TongSoLuong": totals.get(r.id, (0.0, 0))[0],
                "SoDong": totals.get(r.id, (0.0, 0))[1],
            }
            for r in items
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/issues/prepared-preview")
async def preview_prepared_issue(
    order_line_id: int,
    servings: int,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    """FR-INV-05: the UI reads the derived ingredients; it never types them."""
    return await svc.preview_prepared_write_off(
        session, order_line_id=order_line_id, servings=servings
    )


@router.get("/issues/{issue_id}")
async def get_issue(
    issue_id: int,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    """FR-INV-05: a write-off voucher must show its lines, lots and source."""
    from app.modules.catalog.models import Ingredient
    from app.modules.inventory.models import StockIssue, StockIssueLine

    issue = await session.get(StockIssue, issue_id)
    if issue is None:
        raise NotFoundError("Không tìm thấy phiếu xuất kho.")
    from app.modules.inventory.models import IngredientLot, StockMovement

    rows = (
        await session.execute(
            select(StockIssueLine, Ingredient.name, Ingredient.unit)
            .join(Ingredient, Ingredient.id == StockIssueLine.ingredient_id)
            .where(StockIssueLine.issue_id == issue_id)
            .order_by(StockIssueLine.id)
        )
    ).all()
    movements = list(
        (
            await session.execute(
                select(StockMovement).where(
                    StockMovement.issue_line_id.in_([line.id for line, _, _ in rows])
                )
            )
        )
        .scalars()
        .all()
    )
    # A posted line shows the lot its movement drew; a proposed one only knows its own lot.
    lot_of_line = {
        line.id: next(
            (movement.lot_id for movement in movements if movement.issue_line_id == line.id),
            line.lot_id,
        )
        for line, _, _ in rows
    }
    lot_ids = {lot_id for lot_id in lot_of_line.values() if lot_id is not None}
    expiry_by_lot = {
        lot_id: expiry.isoformat() if expiry else None
        for lot_id, expiry in (
            await session.execute(
                select(IngredientLot.id, IngredientLot.expiry_date).where(
                    IngredientLot.id.in_(lot_ids)
                )
            )
        ).all()
    }
    return {
        "MaPhieuXuat": issue.id,
        "LyDo": issue.reason,
        "TrangThai": issue.status,
        "NgayTao": issue.created_at.isoformat() if issue.created_at else None,
        "NguoiLap": issue.created_by,
        "TenNguoiLap": await _user_name(session, issue.created_by),
        "MaPhieuKiemKe": issue.stocktake_id,
        "Nguon": issue.source,
        "GhiChu": issue.note,
        "NguoiDuyet": issue.approved_by,
        "TenNguoiDuyet": await _user_name(session, issue.approved_by),
        "NgayDuyet": issue.approved_at.isoformat() if issue.approved_at else None,
        "lines": [
            {
                "MaChiTietXuat": line.id,
                "MaNguyenLieu": line.ingredient_id,
                "TenNguyenLieu": name,
                "DonViTinh": unit,
                "SoLuong": float(line.quantity),
                "GiaVonUocTinh": None
                if line.estimated_cost is None
                else float(line.estimated_cost),
                "MaLoNguyenLieu": lot_of_line[line.id],
                "HanSuDung": expiry_by_lot.get(lot_of_line[line.id]),
                "MaChiTietOrder": line.order_line_id,
                "SoSuat": line.servings,
            }
            for line, name, unit in rows
        ],
    }


@router.get("/lots")
async def list_lots(
    ingredient_id: int | None = None,
    status: str | None = None,
    in_stock: bool = False,
    search: str | None = None,
    received_from: date | None = None,
    received_to: date | None = None,
    expiry_from: date | None = None,
    expiry_to: date | None = None,
    sort: Literal["oldest", "newest"] = "oldest",
    page: int = 1,
    page_size: int = 20,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    page, page_size = max(1, page), min(max(1, page_size), 100)
    items, total = await queries.list_lots(
        session,
        ingredient_id=ingredient_id,
        status=status,
        page=page,
        page_size=page_size,
        in_stock=in_stock,
        search=search.strip() if search else None,
        received_from=received_from,
        received_to=received_to,
        expiry_from=expiry_from,
        expiry_to=expiry_to,
        newest_first=sort == "newest",
    )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/movements")
async def list_movements(
    ingredient_id: int | None = None,
    lot_id: int | None = None,
    order_line_id: int | None = None,
    kind: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = None,
    receipt_id: int | None = None,
    page: int = 1,
    page_size: int = 20,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    page, page_size = max(1, page), min(max(1, page_size), 100)
    items, total = await queries.list_movements(
        session,
        ingredient_id=ingredient_id,
        lot_id=lot_id,
        order_line_id=order_line_id,
        kind=kind,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
        search=search.strip() if search else None,
        receipt_id=receipt_id,
    )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/stocktakes")
async def list_stocktakes(
    page: int = 1,
    page_size: int = 20,
    status: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    user: Principal = Depends(require_roles(Role.MANAGER, Role.WAREHOUSE)),
    session: AsyncSession = Depends(get_session),
):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    items, total = await svc.list_stocktakes(
        session,
        page=page,
        page_size=page_size,
        status=status,
        date_from=date_from,
        date_to=date_to,
    )
    return {
        "items": [{"MaPhieuKiemKe": r.id, "TrangThai": r.status} for r in items],
        "total": total,
        "page": page,
        "page_size": page_size,
    }
