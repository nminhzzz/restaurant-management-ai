# Bàn giao màn hình Bếp và gọi thêm sau thanh toán

## 1. Màn hình Bếp

### Luồng thao tác

1. Khi thu ngân **Gửi món** thành công, Bếp thấy order và các dòng vừa gửi. Mỗi dòng mới có trạng thái **Chờ làm**. Món còn trong giỏ hoặc mới giữ nguyên liệu chưa xuất hiện trên màn Bếp.
2. Bếp mở màn **Bếp**, thấy các order còn món cần xử lý, ưu tiên lượt gửi cũ trước. Mỗi order hiển thị mã order, bàn hoặc **Mang về**. Mỗi dòng hiển thị tên món, số lượng, ghi chú nếu có, thời điểm gửi và trạng thái. Danh sách cập nhật tự động. Màn chi tiết vẫn hiển thị các dòng đã hoàn thành của order để Bếp đối chiếu.
3. Khi bắt đầu làm, Bếp bấm **Bắt đầu chế biến** trên đúng dòng món. Trạng thái chuyển từ **Chờ làm** sang **Đang chế biến**.
4. Khi đã làm xong và bàn giao cho phục vụ, Bếp bấm **Hoàn thành**. Trạng thái chuyển từ **Đang chế biến** sang **Hoàn thành**. Mốc này xác nhận Bếp đã giao món cho phục vụ.
5. Khi thu ngân gửi thêm món vào order đang mở, dòng mới vào **Chờ làm**. Dòng cũ giữ trạng thái riêng, kể cả khi trùng tên món. Trạng thái **Đã hủy** vẫn được hiển thị khi xem chi tiết, với dòng đã hủy không còn nút xử lý của Bếp.

### Dữ liệu và xử lý

- Dùng dòng `CHI_TIET_ORDER` đã ghi khi gửi món làm nguồn trạng thái. Giữ luồng tạo phiếu bếp và in phiếu hiện có. Nếu một dòng có 3 suất, thao tác áp dụng cho cả 3 suất trên dòng đó.
- Hiện API có luồng `Chờ làm → Đã xác nhận xong → Đã phục vụ`. Thêm **Đang chế biến** và dùng **Hoàn thành** cho mốc bàn giao. Khi đọc dữ liệu cũ, hiển thị **Đã xác nhận xong** và **Đã phục vụ** là dòng đã xử lý xong, không đưa lại vào hàng chờ. Rà enum, ràng buộc dữ liệu, trạng thái ở chi tiết order và quyền của nút cũ để các màn dùng chung quy tắc.
- Vai trò **Bếp** và **Quản lý** được đọc danh sách và cập nhật tiến độ chế biến. **Thu ngân** theo dõi trạng thái ở chi tiết order. API kiểm tra quyền và dòng món có thuộc đúng order. Khóa hoặc cập nhật có điều kiện theo trạng thái hiện tại để hai máy bấm cùng lúc không chuyển sai bước. Bấm lại cùng trạng thái trả kết quả hiện tại. Ghi nhận người thao tác và thời điểm theo cơ chế nhật ký sẵn có.
- Đọc theo lô theo order hoặc theo trang, ưu tiên dữ liệu bếp cần dùng. Khi cập nhật chỉ ghi tiến độ của dòng và nhật ký. Giữ nguyên nghiệp vụ giữ nguyên liệu, xuất FIFO, tính tiền và thanh toán. Dòng **Chờ làm** tiếp tục dùng quy tắc hủy hiện tại. Dòng đã vào chế biến xử lý theo quyền và quy tắc hủy hiện có.
- Lọc hàng chờ theo **trạng thái món**. Thanh toán, gọi thêm bằng order mới hoặc giải phóng bàn vẫn cho Bếp hoàn tất các dòng đã gửi còn việc. Màn Bếp phân biệt các order cùng bàn bằng mã order.

## 2. Thêm món sau khi đã thanh toán, khách vẫn ngồi tại bàn

### Luồng thao tác

1. Order A đã **Đã thanh toán**, bàn vẫn **Đang phục vụ** và còn gắn với A. Thu ngân hoặc quản lý thấy nút **Thêm món** ở màn **Đã thanh toán** và khi mở bàn đó từ sơ đồ bàn. Có thể chú thích **Tạo order mới cho bàn này**.
2. Bấm nút mở màn gọi món với bàn đã chọn sẵn. Thêm món vào giỏ dùng luồng giữ nguyên liệu hiện có. Nếu hủy giỏ hoặc thoát, xử lý nhả giữ theo luồng hiện tại. Bàn vẫn gắn với A cho tới khi gửi thành công.
3. Bấm **Gửi món** tạo order B riêng cho cùng bàn và chuyển liên kết đang phục vụ sang B. Bàn vẫn **Đang phục vụ** trong suốt luồng. Bếp thấy các món của B dưới mã order mới.
4. Thanh toán B tạo hóa đơn riêng của B. Luồng phát hành hoặc in hóa đơn theo chức năng hiện có của từng order. Mở lại A vẫn tra cứu được món, thanh toán và bản in của A. Nếu B đang mở, nút **Gọi thêm** tiếp tục thêm dòng vào B theo luồng hiện có.

### Điều kiện và dữ liệu

- Truyền mã order đã thanh toán dự kiến cùng mã bàn khi mở lượt giữ và gửi order mới. Kiểm tra ở API giữ món và kiểm tra lại ngay trước khi tạo order. Chỉ áp dụng khi bàn còn gắn đúng order đã thanh toán, chưa giải phóng và chưa có order mới tiếp quản. Đơn đang chờ xác minh thanh toán hoặc đóng chưa thu được tiền giữ luồng hiện tại.
- Lượt giữ của order mới thuộc giỏ mới, tách khỏi order A. Dùng giá và công thức hiệu lực của luồng gọi món hiện tại. Khi gửi, kiểm tra bàn dưới khóa và ghi order mới, dòng món, tiêu hao kho, phiếu bếp và liên kết bàn trong cùng giao dịch.
- Giữ cơ chế chống lặp của **Gửi món**. Nếu bấm hai lần, trả lại cùng B. Nếu hai máy mở hai giỏ từ A, chỉ một giỏ được gửi thành công. Máy còn lại được báo tải lại bàn. Lượt giữ bị bỏ được giải phóng theo cơ chế hủy hoặc hết hạn hiện có. Thao tác **Giải phóng bàn** từ màn cũ phải kiểm tra order dự kiến để tránh gỡ B vừa tạo.

## 3. Tiêu chí nghiệm thu

- [ ] Chọn hai món rồi gửi. Bếp thấy đúng bàn, mã order, hai dòng và số lượng. Trước khi gửi, Bếp chưa thấy các món còn trong giỏ.
- [ ] Chuyển món thứ nhất qua **Chờ làm → Đang chế biến → Hoàn thành**. Món thứ hai giữ trạng thái riêng. Tải lại trang vẫn thấy đúng tiến độ. Thu ngân đọc được tiến độ trong chi tiết order và API từ chối cập nhật bằng vai trò Thu ngân.
- [ ] Gửi thêm một dòng trùng tên món. Bếp thấy dòng mới ở **Chờ làm**. Không cho nhảy bước, xử lý dòng đã hủy hoặc cập nhật dòng thuộc order khác.
- [ ] Thanh toán khi Bếp còn món đang chế biến. Bếp vẫn hoàn thành được dòng đó. Kiểm tra cập nhật tiến độ không phát sinh thêm biến động kho và không đổi số tiền đã thu.
- [ ] Thanh toán A, khách chưa rời bàn. Bấm **Thêm món** ngay trên màn hoàn tất, gửi và kiểm tra có B cùng bàn với mã riêng. Thanh toán B và đối chiếu hai hóa đơn, mỗi hóa đơn chỉ chứa món và số tiền của order tương ứng.
- [ ] Mở giỏ sau thanh toán rồi hủy. Chưa tạo order mới và bàn vẫn gắn với A. Thử từ màn cũ sau khi đã giải phóng hoặc chuyển sang B. API từ chối thao tác theo A. Thử nhấn gửi hai lần và hai phiên cùng thao tác để kiểm tra chỉ có một B và một lần xuất kho.

## 4. Điểm nối trong code

- API gửi món và chuyển trạng thái dòng ở [orders.py](../apps/api/src/app/modules/sales/orders.py) và [router.py](../apps/api/src/app/modules/sales/router.py). Giữ món ở [reservations.py](../apps/api/src/app/modules/sales/reservations.py). Kiểm tra liên kết bàn ở [floor.py](../apps/api/src/app/modules/sales/floor.py).
- Web ở [done-step.tsx](../apps/web/src/features/sales/done-step.tsx), [floor-step.tsx](../apps/web/src/features/sales/floor-step.tsx), [sales-workspace.tsx](../apps/web/src/features/sales/sales-workspace.tsx) và [order-detail.tsx](../apps/web/src/features/sales/order-detail.tsx). Đăng ký lối vào màn Bếp theo [modules.ts](../apps/web/src/lib/modules.ts).
