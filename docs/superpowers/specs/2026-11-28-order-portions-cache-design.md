# Lưu sẵn số suất khả dụng cho màn gọi món — design

Nguồn yêu cầu: `docs/ba-handoff-2026-11-28-order-load.md`, phần đầu (việc 1).

## Mục tiêu

Màn gọi món đọc số suất đã lưu thay vì tính lại cho cả thực đơn ở mỗi lần tải. Số suất được
tính lại khi kho, lượt giữ, công thức hoặc cờ của món thay đổi, và chỉ cho các món bị ảnh hưởng.
Giữ món vẫn kiểm tra và phân bổ tồn theo lô trong giao dịch như hiện tại.

Không làm: đổi quy tắc giữ/gửi món, đổi phân quyền, đổi màn quản lý danh mục.

## Quyết định đã chốt (28/11)

| Điểm | Chốt |
| --- | --- |
| Lưu ở đâu | Bảng riêng `SO_SUAT_KHA_DUNG`, mỗi món một dòng. Không khóa dòng `MON_AN` khi tính lại. |
| Thay đổi theo thời gian | Vòng nền 15 giây; tính lại toàn bộ mỗi 5 phút và khi khởi động. |
| Web lấy số mới sau thao tác | API giữ/giảm/bỏ món trả kèm số suất của các món bị ảnh hưởng. |
| Trạng thái "Hết nguyên liệu" | Suy từ số đã lưu: có công thức hiệu lực và số suất = 0. |

## Lược đồ (Khánh bổ sung vào tài liệu 04 và §4.2.2)

`SO_SUAT_KHA_DUNG`

| Cột | Kiểu MySQL | Ràng buộc | Ý nghĩa |
| --- | --- | --- | --- |
| `MaMon` | BIGINT | PK, FK → `MON_AN.MaMon` | Món |
| `SoSuat` | INT | NULL | Số suất còn giữ được; NULL khi món chưa có công thức hiệu lực |
| `PhienBan` | BIGINT | NOT NULL, mặc định 0 | Tăng khi số suất đổi hoặc cờ/công thức của món đổi; web chỉ nhận phiên bản lớn hơn bản đang hiện |
| `ThoiDiemTinh` | DATETIME(3) | NOT NULL, mặc định CURRENT_TIMESTAMP(3) | Lần tính gần nhất có ghi |

Bảng là dữ liệu dẫn xuất: xóa hết rồi tính lại vẫn ra cùng kết quả.

## Cách tính

- Công thức tính giữ nguyên `available_portions_for_dishes`: tồn khả dụng của nguyên liệu = tổng
  (tồn lô hợp lệ − lượng đang giữ còn hiệu lực trên lô); số suất = min(floor(tồn khả dụng / định
  lượng)). Món không có công thức hiệu lực lưu NULL.
- Trạng thái hiển thị: `Đã xóa` → `Nháp` (cờ thiếu công thức) → `Hết nguyên liệu` (SoSuat = 0) →
  `Tạm dừng phục vụ` → `Hoạt động`. Thứ tự giống `display_status_for` hiện tại.

## Phát hiện thay đổi

Một listener `after_flush` trên session ghi nhận vào `session.info`:

- `IngredientLot`, `StockMovement`, `Ingredient` mới/đổi/xóa → mã nguyên liệu;
- `Reservation` mới/đổi → mã công thức của lượt giữ (nhả giữ xóa chi tiết lô bằng lệnh bulk,
  nên lấy nguyên liệu qua công thức chứ không qua chi tiết);
- `Recipe`, `RecipeItem` mới/đổi/xóa → món của công thức;
- `Dish` mới/đổi → mã món.

Sau commit, tập này được đưa vào hàng đợi trong tiến trình và đánh thức worker; rollback thì bỏ.
Lệnh bulk `update(IngredientLot)` của vòng trạng thái lô không đi qua listener, nên được phủ bởi
lần tính toàn bộ khi đổi ngày và mỗi 5 phút.

API giữ/giảm/bỏ món lấy tập thay đổi của chính session trước commit, tính lại ngay sau commit và
trả kết quả trong phản hồi; tập đó không đưa vào hàng đợi nữa để khỏi tính hai lần. Việc tính lại
chạy trên một session riêng: nếu lỗi (ví dụ chờ khóa quá hạn), lượt giữ đã commit vẫn được trả về,
`SoSuatMon` rỗng và tập thay đổi chuyển cho worker.

`GET /catalog/dishes` và `GET /catalog/dishes/portions` xử lý hàng đợi của tiến trình trước khi đọc,
nên ghi xong đọc lại luôn thấy số mới; khi worker đã làm xong thì bước này không tốn câu SQL nào.

## Tính lại an toàn khi đồng thời

1. Giao dịch A: quy tập thay đổi ra danh sách món (món dùng nguyên liệu trong công thức hiệu lực
   + món được nêu trực tiếp), tạo dòng còn thiếu, commit.
2. Giao dịch B: câu đầu tiên là `SELECT … FOR UPDATE` trên các dòng `SO_SUAT_KHA_DUNG`, theo thứ
   tự `MaMon`. Sau khi có khóa mới đọc lô và lượt giữ, nên ảnh chụp đọc của InnoDB được lập sau
   mọi giao dịch nghiệp vụ đã commit trước đó. Chỉ ghi dòng có giá trị đổi và tăng `PhienBan`.
   Hai lần tính chồng nhau được tuần tự hóa; lần ghi sau luôn thấy dữ liệu mới nhất.

## Vòng nền (mỗi tiến trình API)

- Khởi động: lượt đầu của worker tính toàn bộ (lấp dữ liệu cũ sau migration). Nếu một món chưa có
  dòng, `GET /catalog/dishes` tự tính món đó.
- Worker chờ hàng đợi, tối đa 15 giây mỗi lượt. Có việc thì tính ngay. Hết 15 giây thì: đánh dấu
  lượt giữ hết hạn (sinh thay đổi qua listener); nếu Business Date hoặc ngày lịch đổi thì kích hoạt
  phiên bản giá/công thức đến hạn và tính toàn bộ; cứ 5 phút tính toàn bộ một lần.
- Lỗi ở một lượt được log và lượt sau hoặc lần tính toàn bộ kế tiếp sửa lại.

## API

- `GET /catalog/dishes`: giữ nguyên dạng trả về. Đọc số suất đã lưu; trạng thái suy ra như trên.
  Kích hoạt phiên bản đến hạn bằng hai câu kiểm tra gộp thay vì từng món.
- `GET /catalog/dishes/portions` (Quản lý, Thu ngân): `[{MaMon, SoSuatKhaDung, TrangThai, PhienBan}]`
  cho món chưa xóa. Một câu SQL.
- `POST/PATCH/DELETE /sales/holds…` và `POST /sales/holds/release`: thêm `SoSuatMon` với cùng dạng
  phần tử cho các món bị ảnh hưởng.

## Web (`order-step.tsx`)

- Bàn, nhóm món, thực đơn và chi tiết đơn tải một lần khi mở màn.
- Mỗi 5 giây khi tab hiển thị gọi `GET /catalog/dishes/portions`, gộp các lần gọi trùng. Nếu tập
  mã món khác thực đơn đang có (món mới, món bị xóa) thì tải lại thực đơn; ngoài ra tải lại thực đơn
  mỗi 60 giây để cập nhật tên và giá.
- Áp `SoSuatMon` từ phản hồi giữ món; mỗi món chỉ nhận phiên bản lớn hơn bản đang hiện.
- Giữ món bị từ chối vì thiếu tồn: báo lý do và đọc lại số suất ngay.

## Nghiệm thu

Theo mục "Nghiệm thu và đo lại" của handoff; ví dụ gà rang/gà luộc thành test API.

## Giới hạn đã biết

- Script ghi thẳng CSDL ngoài tiến trình API (seed) không qua listener; lần tính toàn bộ kế tiếp
  (tối đa 5 phút) sửa lại.
- Nếu bảng bị xóa trắng và tính lại, `PhienBan` bắt đầu lại từ 1; màn đang mở cần tải lại trang.
