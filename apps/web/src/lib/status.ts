export type StatusTone =
  "neutral" | "primary" | "success" | "warning" | "danger" | "muted";

// docs/design/tokens.md §2.3 — keys are the status values stored in the database.
const TONES: Record<string, StatusTone> = {
  "Hoạt động": "success",
  "Đã thanh toán": "success",
  "Còn hạn": "success",
  "Đang áp dụng": "success",
  "Chờ áp dụng": "muted",
  Trống: "success",
  "Chờ xác minh thanh toán": "warning",
  "Tạm tính": "warning",
  "Hết nguyên liệu": "danger",
  "Đã hủy": "danger",
  "Hết hạn": "danger",
  "Đang mở": "primary",
  "Chờ làm": "primary",
  "Chờ in": "primary",
  "Chờ xác nhận": "primary",
  "Đang phục vụ": "primary",
  Ẩn: "neutral",
  "Đã khóa": "neutral",
  "Đã phục vụ": "neutral",
  Nháp: "muted",
  "Hiệu lực": "success",
  "Đang kiểm kê": "primary",
  "Đã xác nhận": "success",
  "Chờ duyệt": "warning",
  "Đã từ chối": "danger",
  // Electronic invoice (handoff 2026-11-28).
  "Chưa phát hành": "muted",
  "Chờ phát hành": "primary",
  "Đã phát hành": "success",
  "Phát hành lỗi": "danger",
  "Chưa rõ kết quả": "warning",
  // Kitchen progress of a sent dish (handoff 2026-11-29); the old flow's done states stay neutral.
  "Đang chế biến": "warning",
  "Hoàn thành": "success",
  "Đã xác nhận xong": "neutral",
  // Mailing the e-invoice PDF (handoff 2026-11-29).
  "Đang gửi": "primary",
  "Đã gửi": "success",
  "Gửi lỗi": "danger",
};

export function statusTone(status: string | null | undefined): StatusTone {
  return (status && TONES[status]) || "neutral";
}
