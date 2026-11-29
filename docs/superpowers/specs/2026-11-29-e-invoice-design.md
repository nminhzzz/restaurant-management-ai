# Phát hành hóa đơn điện tử sau thanh toán — design

Nguồn yêu cầu: `docs/ba-handoff-2026-11-28-order-load.md`, mục "Bổ sung nghiệp vụ phát hành hóa đơn
điện tử".

## Quyết định đã chốt (28–29/11)

| Điểm | Chốt |
| --- | --- |
| Nhà cung cấp | Chưa chọn. Dùng simulator nội bộ sau một interface; đầu nối thật cắm vào sau. |
| Người mua | Mặc định khách lẻ. Mục **Xuất hóa đơn cho công ty** mở 3 ô bắt buộc: tên công ty, MST, địa chỉ (chốt 29/11). |
| Email | Tùy chọn cho cả khách lẻ và công ty. Có email thì gửi đúng PDF đã lưu qua SMTP (Gmail khi demo) sau khi phát hành; tiêu đề sandbox ghi "Hóa đơn thử nghiệm" (chốt 29/11). |
| Thuế | Giá bán đã gồm VAT. Tách tiền trước thuế/tiền thuế theo `EINVOICE_VAT_RATE` (mặc định 8%). |
| PDF | Sinh bằng `fpdf2` + font DejaVu Sans; lưu bytes lúc phát hành, in lại mở đúng file đó. |

## Luồng

1. Trước thanh toán: giữ nút **In phiếu tạm tính** hiện có (`/provisional-invoice`, tiêu đề
   "PHIẾU TẠM TÍNH - CHƯA THANH TOÁN").
2. Thanh toán thành công: luồng cũ vẫn tạo `HOA_DON` và bản chụp `NoiDungChup`. Màn **Đã thanh
   toán** tự mở popup **Phát hành hóa đơn điện tử** (một lần); mở popup không gửi gì.
3. **Xác nhận phát hành**: API khóa `HOA_DON`, tạo một dòng `HOA_DON_DIEN_TU` trạng thái
   **Chờ phát hành** với mã tham chiếu cố định `RMSB-<MaHoaDon>` (sandbox) / `RM-<MaHoaDon>`,
   commit, rồi mới gọi nhà cung cấp.
4. Kết quả: **Đã phát hành** (lưu số, ký hiệu, mã tra cứu, PDF), **Phát hành lỗi** (nhà cung cấp
   từ chối), **Chưa rõ kết quả** (timeout). Lỗi phát hành không đổi trạng thái thanh toán.
5. **Kiểm tra trạng thái** tra cứu theo mã tham chiếu; không thấy thì vẫn giữ **Chưa rõ kết quả**.
   Một yêu cầu **Chờ phát hành** quá 3 lần timeout + 5 giây (tiến trình chết giữa chừng) chuyển
   sang **Chưa rõ kết quả**. **Thử lại** (cho Phát hành lỗi và Chưa rõ kết quả) luôn tra cứu trước;
   chỉ gửi lại khi nhà cung cấp chưa có hóa đơn đó, và gửi cùng mã tham chiếu.
   Khi nhà cung cấp đã phát hành, trạng thái **Đã phát hành** được commit trước khi lấy PDF; lấy PDF
   lỗi thì lần mở **Xem/In** đầu tiên lấy lại.
6. **Xem/In hóa đơn điện tử** mở PDF đã lưu ở tab mới. Mở lại đơn và in lại vẫn là file đó.
7. **Gửi email** (29/11): hóa đơn vừa sang **Đã phát hành** và có email thì gửi PDF đã lưu, một
   lần. Trạng thái thư (Đang gửi / Đã gửi / Gửi lỗi) lưu riêng; gửi lỗi thì hóa đơn vẫn **Đã
   phát hành** và vẫn in được. **Gửi lại email** cho sửa địa chỉ nhận rồi gửi lại cùng hóa đơn,
   không phát hành thêm; nội dung hóa đơn (`DuLieuGui`) giữ địa chỉ lúc phát hành.
8. Bỏ nút **In hóa đơn** và **In lại** hóa đơn nội bộ khỏi màn Đã thanh toán và màn chi tiết đơn.
   Nội dung hóa đơn nội bộ vẫn xem được để đối soát; API `/invoice/reprint` giữ cho dữ liệu cũ.

## Chống phát hành trùng

- `HOA_DON_DIEN_TU.MaHoaDon` và `MaThamChieu` đều UNIQUE: mỗi đơn đúng một yêu cầu gốc.
- Hai lần bấm hoặc hai máy: lần sau chờ khóa `HOA_DON`, thấy **Chờ phát hành** hoặc
  **Đã phát hành** thì trả trạng thái hiện tại, không gửi.
- Đầu nối phải coi `issue` theo mã tham chiếu là idempotent và có `lookup` theo mã đó.

## Lược đồ (Khánh bổ sung vào tài liệu 04 và §4.2.2)

`HOA_DON_DIEN_TU`: `MaHoaDonDienTu` PK; `MaHoaDon` FK UNIQUE; `MaThamChieu` UNIQUE; `NhaCungCap`;
`MoiTruong` (sandbox/production); `TrangThai`; `DuLieuGui` JSON (dòng món, tách thuế, người bán,
người mua); `MaGiaoDichNCC`; `MauSo`; `KyHieu`; `SoHoaDonDienTu`; `ThoiDiemPhatHanh`; `MaTraCuu`;
`LoiPhatHanh`; `NoiDungPdf` MEDIUMBLOB; `SoLanGui`; `NguoiPhatHanh` FK `NGUOI_DUNG`;
`ThoiDiemTao`; `ThoiDiemCapNhat`. Migration `d29112600001`.

Gửi email (migration `d29112600003`): `EmailNhan`; `TrangThaiEmail` (Đang gửi / Đã gửi /
Gửi lỗi); `SoLanGuiEmail`; `LoiGuiEmail`; `ThoiDiemGuiEmail`.

## API (Thu ngân, Quản lý; đơn đã thanh toán)

- `GET /sales/orders/{id}/e-invoice`: trạng thái và nội dung đã chốt (cho popup).
- `POST /sales/orders/{id}/e-invoice` `{NguoiMua?}`: xác nhận phát hành / thử lại.
- `POST /sales/orders/{id}/e-invoice/check`: kiểm tra trạng thái.
- `GET /sales/orders/{id}/e-invoice/pdf`: PDF đã phát hành (`Cache-Control: private, no-store`).
- `POST /sales/orders/{id}/e-invoice/email` `{Email}`: gửi lại PDF đã lưu, có thể tới địa chỉ đã sửa.

## Cấu hình (`.env`)

`EINVOICE_PROVIDER=simulator`, `EINVOICE_ENVIRONMENT=sandbox`, `EINVOICE_VAT_RATE=8`,
`EINVOICE_SELLER_TAX_CODE`, `EINVOICE_TEMPLATE=1`, `EINVOICE_SERIES=C26TSB`,
`EINVOICE_TIMEOUT_SECONDS=10`, `EINVOICE_SIMULATOR_MODE=ok|error|timeout` (giả lập lỗi để nghiệm
thu). API từ chối khởi động nếu dùng simulator với `EINVOICE_ENVIRONMENT=production`.

Email: `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_SECURITY=starttls` (hoặc `ssl` với
cổng 465), `SMTP_USERNAME`, `SMTP_PASSWORD` (App Password của Gmail, không phải mật khẩu đăng
nhập), `SMTP_FROM` (mặc định bằng `SMTP_USERNAME`), `SMTP_TIMEOUT_SECONDS=10`. Thiếu cấu hình thì
vẫn phát hành, thư ghi **Gửi lỗi**.

## Bảo mật

Đầu nối chạy ở backend; khóa API đọc từ môi trường. Log chỉ ghi mã tham chiếu và trạng thái,
không ghi khóa hay thông tin người mua. Endpoint PDF yêu cầu đăng nhập và đúng vai trò.

## Cần chốt trước khi bật môi trường thật

- Nhà cung cấp, tài khoản sandbox và tài liệu API (idempotency theo mã tham chiếu, tra cứu, PDF).
- Mẫu số, ký hiệu, MST người bán, thuế suất áp dụng cho nhà hàng.
- Thời điểm lập hóa đơn theo nghiệp vụ, quy trình hoàn tiền/điều chỉnh/thay thế hóa đơn.
- Nhà cung cấp thật thường tự gửi thư cho người mua; khi đó tắt bước gửi SMTP để khỏi gửi hai lần.
- Webhook (nếu nhà cung cấp dùng): xác thực, chống trùng và sai thứ tự.
- Tài liệu 03 đang xếp "hóa đơn điện tử" vào mức Won't (dòng 1031) và báo cáo §1.4.3, §6 ghi
  ngoài phạm vi: cần sửa tài liệu cho khớp.

## Giới hạn đã biết

- Mỗi `HOA_DON` chỉ có một dòng `HOA_DON_DIEN_TU`. Hóa đơn đã phát hành ở sandbox không phát hành
  lại được khi chuyển sang môi trường thật; dữ liệu demo cần xóa trước khi bật thật.

## Giới hạn của simulator

Simulator nhớ hóa đơn trong bộ nhớ tiến trình. Sau khi API khởi động lại, tra cứu một yêu cầu
**Chưa rõ kết quả** sẽ không thấy và cho phép gửi lại với cùng mã tham chiếu và cùng số (số đánh
theo `MaHoaDon`), nên không sinh số mới.
