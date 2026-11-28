import app.modules.ai.models
import app.modules.catalog.models
import app.modules.inventory.models
import app.modules.sales.models
import app.modules.settings.models
import app.shared.audit  # noqa: F401
from app.shared.base import Base

EXPECTED_TABLES = {
    "VAI_TRO",
    "NGUOI_DUNG",
    "CAU_HINH_HE_THONG",
    "LICH_GIO_BUSINESS_DATE",
    "NHAT_KY_HE_THONG",
    "NHOM_MON",
    "MON_AN",
    "SO_SUAT_KHA_DUNG",
    "LICH_SU_GIA_MON",
    "CONG_THUC",
    "CHI_TIET_CONG_THUC",
    "NGUYEN_LIEU",
    "NHA_CUNG_CAP",
    "BAN",
    "ORDER",
    "CHI_TIET_ORDER",
    "LICH_SU_DOI_BAN",
    "HOA_DON",
    "HOA_DON_DIEN_TU",
    "GIAO_DICH_THANH_TOAN",
    "NGOAI_LE_THANH_TOAN",
    "PHIEU_BEP",
    "GIU_CHO_MON",
    "CHI_TIET_GIU_CHO",
    "PHIEU_NHAP_KHO",
    "CHI_TIET_PHIEU_NHAP",
    "LO_NGUYEN_LIEU",
    "PHIEU_XUAT_KHO",
    "CHI_TIET_PHIEU_XUAT",
    "PHIEU_KIEM_KE",
    "CHI_TIET_KIEM_KE",
    "GIAO_DICH_KHO",
    "LICH_SU_GIA_BINH_QUAN",
    "PHIEN_CHAT_AI",
    "TRUY_VAN_AI",
    "DEM_ORDER",
    "DEM_HOA_DON",
    "HAN_MUC_AI_NGAY",
    "BO_NHO_DEM_SQL_AI",
}

EXPECTED_INDEXES = {
    ("ORDER", ("BusinessDate", "MaBan")),
    ("CHI_TIET_ORDER", ("MaMon", "MaOrder")),
    ("GIAO_DICH_KHO", ("MaNguyenLieu", "ThoiDiem")),
    ("LO_NGUYEN_LIEU", ("MaNguyenLieu", "TrangThai", "NgayNhap")),
    ("GIAO_DICH_THANH_TOAN", ("MaOrder", "TrangThai")),
    ("NGUOI_DUNG", ("MaVaiTro",)),
    ("NHAT_KY_HE_THONG", ("ThoiDiem",)),
    ("HOA_DON", ("ThoiDiemXuat",)),
    ("TRUY_VAN_AI", ("MaPhien", "ThoiDiem")),
    ("ORDER", ("BusinessDate", "TrangThai")),
    ("CHI_TIET_ORDER", ("MaOrder", "TrangThai")),
    ("GIAO_DICH_THANH_TOAN", ("BusinessDate", "TrangThai")),
    ("HOA_DON", ("BusinessDate",)),
    ("GIAO_DICH_KHO", ("BusinessDate", "LoaiGiaoDich")),
    ("GIU_CHO_MON", ("MaLuotChon", "TrangThai")),
    ("GIU_CHO_MON", ("TrangThai", "ThoiDiemHetHan")),
    ("CHI_TIET_GIU_CHO", ("MaLoNguyenLieu", "MaGiuCho")),
}

# Real money depends on these: a repeated webhook cannot settle twice and an
# invoice number cannot be issued twice (report Bảng 30 "Không trùng lặp").
EXPECTED_UNIQUE_INDEXES = {
    ("HOA_DON", ("SoHoaDon",)),
    ("GIAO_DICH_THANH_TOAN", ("MaGiaoDichNganHang",)),
    ("NGOAI_LE_THANH_TOAN", ("MaGiaoDichCong",)),
}


def test_the_schema_has_the_report_tables_counter_and_technical_ai_state() -> None:
    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_the_index_strategy_of_section_3_2_3_is_present() -> None:
    for table, columns in EXPECTED_INDEXES:
        indexes = Base.metadata.tables[table].indexes
        assert any(tuple(c.name for c in index.columns) == columns for index in indexes), table


def test_payment_identifiers_are_unique_in_the_schema() -> None:
    from sqlalchemy import UniqueConstraint

    for table, columns in EXPECTED_UNIQUE_INDEXES:
        model = Base.metadata.tables[table]
        unique_indexes = {
            tuple(column.name for column in index.columns)
            for index in model.indexes
            if index.unique
        }
        unique_constraints = {
            tuple(column.name for column in constraint.columns)
            for constraint in model.constraints
            if isinstance(constraint, UniqueConstraint)
        }
        assert columns in unique_indexes | unique_constraints, (table, columns)
