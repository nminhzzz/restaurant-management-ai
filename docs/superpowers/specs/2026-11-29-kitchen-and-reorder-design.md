# Màn Bếp và thêm món sau thanh toán — design

Nguồn yêu cầu: `docs/ba-handoff-2026-11-29-kitchen-and-reorder.md` (Khánh, 29/11). File này ghi các
quyết định triển khai; nghiệp vụ và tiêu chí nghiệm thu theo handoff.

## Quyết định đã chốt (29/11)

| Điểm | Chốt |
| --- | --- |
| Vai trò Bếp | Là vai trò `WAREHOUSE` hiện có (báo cáo §2: Bếp chế biến và quản lý kho). Không thêm vai trò, không đổi phạm vi view AI. |
| Lược đồ | Không migration. `CHI_TIET_ORDER.TrangThai` là `VARCHAR(20)` không ràng buộc giá trị; người thao tác và thời điểm ghi vào `NHAT_KY_HE_THONG`. |
| Làm mới | Màn Bếp hỏi lại API mỗi 5 giây (như các màn POS khác); không websocket. |
| Lối vào | Module mới **Bếp** (`/kitchen`) cho Quản lý và Bếp trong `lib/modules.ts`. |

## 1. Màn Bếp

**Trạng thái dòng**: `Chờ làm → Đang chế biến → Hoàn thành`; `Đã hủy` giữ nguyên quy tắc cũ.
`Đã xác nhận xong` và `Đã phục vụ` (dữ liệu cũ) là đã xong: không vào hàng chờ, không có nút.
Seed demo ghi dòng đã xong là `Hoàn thành`.

**API**

- `GET /sales/kitchen` (Quản lý, Bếp): các order có ít nhất một dòng `Chờ làm` hoặc `Đang chế biến`,
  xếp theo lượt gửi cũ nhất còn việc, tối đa 50 order. Mỗi order: mã, mã hiển thị, bàn hoặc
  Mang về, trạng thái order, và **mọi** dòng (kể cả Hoàn thành, Đã hủy) với tên món, số lượng,
  ghi chú, thời điểm gửi, trạng thái. Đọc theo lô: một truy vấn order, một truy vấn dòng, một truy
  vấn tên món và bàn.
- `PATCH /sales/orders/{order_id}/lines/{line_id}/status` `{to}`: chỉ Quản lý và Bếp (Thu ngân 403).
  Khóa dòng (`FOR UPDATE`), kiểm tra dòng thuộc order (404 nếu không). Nếu đã ở `to` thì trả trạng
  thái hiện tại, không ghi gì. Chỉ cho bước kế tiếp; dòng đã hủy hoặc đã xong trả 422. Không đụng
  order, kho, tiền; áp dụng cả khi order đã thanh toán hoặc bàn đã giải phóng. Ghi nhật ký
  `KITCHEN_LINE_STATUS` (trước/sau).
- Chi tiết order (Thu ngân) vẫn trả `TrangThai` từng dòng; nút chuyển trạng thái bị bỏ khỏi màn
  chi tiết order, tiến độ chỉ hiển thị.

**Web**: trang `/kitchen` liệt kê thẻ order (mã order, bàn/Mang về, giờ gửi); mỗi dòng có badge trạng
thái và một nút đúng bước kế tiếp (**Bắt đầu chế biến** / **Hoàn thành**). Dòng đã xong/đã hủy hiển
thị mờ, không nút. Lỗi 422 (máy khác đã chuyển) thì tải lại danh sách.

## 2. Thêm món sau thanh toán

- Tham số mới `MaOrderDaThanhToan` (`paid_order_id`) trên `POST /sales/holds` và `POST /sales/orders`.
- Kiểm tra (khi giữ món, và lại dưới khóa bàn ngay trước khi tạo order): bàn tồn tại, đang
  **Đang phục vụ**, `MaOrderDangPhucVu` = order dự kiến, order đó **Đã thanh toán** và cùng bàn.
  Sai bất kỳ điều kiện nào: 422 "Bàn đã thay đổi. Vui lòng tải lại sơ đồ bàn." Đơn chờ xác minh
  hoặc đóng chưa thu tiền không phải `Đã thanh toán` nên bị từ chối.
- Lượt giữ thuộc giỏ mới (`MaOrder` null), tách khỏi A. Gửi món tạo B trong cùng giao dịch hiện có
  (dòng, xuất kho, phiếu bếp) và chuyển `MaOrderDangPhucVu` sang B; bàn vẫn Đang phục vụ.
- Chống lặp: giữ `request_id` của Gửi món (bấm hai lần trả cùng B). Hai giỏ từ A: giỏ thứ hai bị
  từ chối vì bàn đã gắn B. Giải phóng bàn đã kiểm tra order dự kiến sẵn.
- Web: URL bán hàng thêm `after=<A>`. Nút **Thêm món** (chú thích "Tạo order mới cho bàn này") ở màn
  **Đã thanh toán** (khi đơn có bàn) và ở sơ đồ bàn khi order đang gắn là `Đã thanh toán`. Giỏ lưu theo
  khóa riêng `after-<A>`. Bàn đã đổi thì API báo lỗi và người dùng tải lại.

## Kiểm thử

API: luồng chuyển trạng thái, bấm lặp, nhảy bước, dòng đã hủy, dòng của order khác, Thu ngân bị
từ chối, cập nhật sau thanh toán không đổi kho/tiền, hàng chờ Bếp lọc đúng và xếp đúng; thêm món sau
thanh toán tạo B, hai hóa đơn riêng, hủy giỏ không tạo B, A đã giải phóng hoặc đã có B thì bị từ chối,
gửi hai lần một B. Web: màn Bếp (nút theo trạng thái, gọi đúng API), nút Thêm món ở màn Đã thanh toán.

## Kế hoạch thực hiện

1. API trạng thái dòng + hàng chờ Bếp + test (sửa test cũ dùng luồng cũ, seed demo).
2. API thêm món sau thanh toán + test.
3. Web màn Bếp + module + test.
4. Web Thêm món (done-step, floor-step, sales-workspace, order-step) + bỏ nút trạng thái ở chi tiết
   order + test.
5. Gate đầy đủ, review, PR kèm hướng dẫn chạy thử.
