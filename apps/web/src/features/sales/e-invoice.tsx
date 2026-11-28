"use client";

import { FileText, RefreshCw, Send } from "lucide-react";
import { useCallback, useState } from "react";

import { StatusBadge } from "@/components/page-states";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, apiFetch, apiFetchBlob } from "@/lib/api-client";
import { formatDateTime, formatVnd } from "@/lib/format";
import { useResource } from "@/lib/use-resource";

type Line = {
  STT: number;
  TenMon: string;
  SoLuong: number;
  ThanhTienChuaThue: string;
  ThanhTien: string;
};

type Buyer = {
  KhachLe?: boolean;
  HoTen?: string | null;
  TenDonVi?: string | null;
  MaSoThue?: string | null;
  DiaChi?: string | null;
  Email?: string | null;
};

export type EInvoice = {
  TrangThai: string;
  ThuNghiem: boolean;
  MauSo: string | null;
  KyHieu: string | null;
  SoHoaDon: string | null;
  ThoiDiemPhatHanh: string | null;
  MaTraCuu: string | null;
  Loi: string | null;
  CoPdf: boolean;
  NoiDung?: {
    NguoiBan?: { Ten?: string | null; MaSoThue?: string | null } | null;
    NguoiMua?: Buyer | null;
    ThueSuat?: string | null;
    lines?: Line[] | null;
    TongTienChuaThue?: string | null;
    TongTienThue?: string | null;
    TongTien?: string | null;
  };
};

const BUYER_FIELDS: [keyof Buyer, string][] = [
  ["HoTen", "Họ tên người mua"],
  ["TenDonVi", "Tên đơn vị"],
  ["MaSoThue", "Mã số thuế"],
  ["DiaChi", "Địa chỉ"],
  ["Email", "Email nhận hóa đơn"],
];

function messageOf(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/**
 * Handoff 2026-11-28: the paid order's electronic invoice. Opening the popup sends
 * nothing; "Xác nhận phát hành" does. Once issued, Xem/In opens the provider's PDF of
 * that same invoice in a new tab, every time.
 */
export function EInvoicePanel({
  orderId,
  autoOpen = false,
}: {
  orderId: number;
  autoOpen?: boolean;
}) {
  const fetcher = useCallback(
    () => apiFetch<EInvoice>(`/sales/orders/${orderId}/e-invoice`),
    [orderId],
  );
  const resource = useResource(fetcher);
  // The latest reply of an action; it supersedes the first load.
  const [latest, setLatest] = useState<EInvoice | null>(null);
  const data = latest ?? (resource.status === "ready" ? resource.data : null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [manualOpen, setManualOpen] = useState(false);
  const [autoDismissed, setAutoDismissed] = useState(false);
  const [buyer, setBuyer] = useState<Buyer>({});
  // Right after payment the popup opens by itself until it is closed once.
  const open =
    manualOpen ||
    (autoOpen && !autoDismissed && data?.TrangThai === "Chưa phát hành");
  function setOpen(next: boolean) {
    setManualOpen(next);
    if (!next) setAutoDismissed(true);
  }

  async function act(path: string, body?: unknown) {
    setError(null);
    setBusy(true);
    try {
      const next = await apiFetch<EInvoice>(path, {
        method: "POST",
        body: body ?? {},
      });
      setLatest(next);
      if (next.TrangThai !== "Chưa phát hành") setOpen(false);
    } catch (e: unknown) {
      setError(messageOf(e, "Không gửi được yêu cầu phát hành."));
    } finally {
      setBusy(false);
    }
  }

  const issue = () => {
    const filled = Object.fromEntries(
      Object.entries(buyer).filter(([, value]) => String(value ?? "").trim()),
    );
    return act(`/sales/orders/${orderId}/e-invoice`, {
      NguoiMua: Object.keys(filled).length > 0 ? filled : null,
    });
  };
  const retry = () => act(`/sales/orders/${orderId}/e-invoice`);
  const check = () => act(`/sales/orders/${orderId}/e-invoice/check`);

  async function viewPdf() {
    if (busy) return;
    setError(null);
    setBusy(true);
    // Open the tab inside the click so the browser does not block it, then fill it.
    const tab = window.open("", "_blank");
    try {
      const blob = await apiFetchBlob(`/sales/orders/${orderId}/e-invoice/pdf`);
      const url = URL.createObjectURL(blob);
      if (tab) tab.location.href = url;
      else
        setError(
          "Trình duyệt chặn tab mới. Cho phép cửa sổ bật lên rồi bấm lại.",
        );
      // Long enough to reload, save or print from the viewer; freed afterwards.
      window.setTimeout(() => URL.revokeObjectURL(url), 30 * 60_000);
    } catch (e: unknown) {
      tab?.close();
      setError(messageOf(e, "Không mở được bản PDF hóa đơn điện tử."));
    } finally {
      setBusy(false);
    }
  }

  if (resource.status === "error" && !latest)
    return (
      <div className="w-full rounded-control border border-border p-4 text-left">
        <p role="alert" className="text-sm text-danger-fg">
          {resource.message}
        </p>
        <Button
          size="sm"
          variant="secondary"
          className="mt-2"
          onClick={resource.reload}
        >
          Tải lại
        </Button>
      </div>
    );
  if (!data) return null;

  const status = data.TrangThai;
  const content = data.NoiDung ?? {};
  return (
    <section
      aria-label="Hóa đơn điện tử"
      className="w-full space-y-3 rounded-control border border-border p-4 text-left"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">Hóa đơn điện tử</h3>
        <div className="flex items-center gap-2">
          {data.ThuNghiem && (
            <span className="rounded-badge bg-warning-subtle px-2 py-0.5 text-xs font-semibold text-warning-fg">
              Thử nghiệm (sandbox)
            </span>
          )}
          <StatusBadge status={status} />
        </div>
      </div>

      {status === "Đã phát hành" && (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-muted">Ký hiệu / Số</dt>
          <dd className="text-right font-mono font-semibold">
            {data.KyHieu} / {data.SoHoaDon}
          </dd>
          {data.ThoiDiemPhatHanh && (
            <>
              <dt className="text-muted">Phát hành lúc</dt>
              <dd className="text-right">
                {formatDateTime(data.ThoiDiemPhatHanh)}
              </dd>
            </>
          )}
          {data.MaTraCuu && (
            <>
              <dt className="text-muted">Mã tra cứu</dt>
              <dd className="text-right font-mono">{data.MaTraCuu}</dd>
            </>
          )}
        </dl>
      )}
      {data.Loi && status !== "Đã phát hành" && (
        <p className="text-sm text-danger-fg">{data.Loi}</p>
      )}
      {error && (
        <p role="alert" className="text-sm text-danger-fg">
          {error}
        </p>
      )}

      <div className="flex flex-wrap gap-2">
        {status === "Chưa phát hành" && (
          <Button size="sm" onClick={() => setOpen(true)}>
            <Send />
            Phát hành hóa đơn điện tử
          </Button>
        )}
        {(status === "Phát hành lỗi" || status === "Chưa rõ kết quả") && (
          <Button size="sm" onClick={retry} disabled={busy}>
            <RefreshCw />
            Thử lại
          </Button>
        )}
        {(status === "Chờ phát hành" || status === "Chưa rõ kết quả") && (
          <Button size="sm" variant="secondary" onClick={check} disabled={busy}>
            <RefreshCw />
            Kiểm tra trạng thái
          </Button>
        )}
        {status === "Đã phát hành" && data.CoPdf && (
          <Button size="sm" onClick={viewPdf} disabled={busy}>
            <FileText />
            Xem/In hóa đơn điện tử
          </Button>
        )}
      </div>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="w-[min(36rem,calc(100vw-2rem))]">
          <DialogHeader>
            <DialogTitle>Phát hành hóa đơn điện tử</DialogTitle>
            <DialogDescription>
              Nội dung đã chốt lúc thanh toán. Chưa gửi gì cho tới khi bấm Xác
              nhận phát hành.
            </DialogDescription>
          </DialogHeader>
          {data.ThuNghiem && (
            <p className="rounded-control bg-warning-subtle p-2 text-sm font-semibold text-warning-fg">
              Môi trường thử nghiệm: hóa đơn không có giá trị pháp lý.
            </p>
          )}
          <ul className="divide-y divide-border text-sm">
            {(content.lines ?? []).map((line) => (
              <li key={line.STT} className="flex justify-between gap-2 py-1.5">
                <span>
                  {line.TenMon} × {line.SoLuong}
                </span>
                <span className="tabular-nums">
                  {formatVnd(Number(line.ThanhTien))}
                </span>
              </li>
            ))}
          </ul>
          <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-1 text-sm">
            <dt className="text-muted">Tiền hàng chưa thuế</dt>
            <dd className="text-right tabular-nums">
              {formatVnd(Number(content.TongTienChuaThue ?? 0))}
            </dd>
            <dt className="text-muted">Thuế GTGT {content.ThueSuat}%</dt>
            <dd className="text-right tabular-nums">
              {formatVnd(Number(content.TongTienThue ?? 0))}
            </dd>
            <dt className="font-semibold">Tổng tiền thanh toán</dt>
            <dd className="text-right font-semibold tabular-nums">
              {formatVnd(Number(content.TongTien ?? 0))}
            </dd>
          </dl>
          <fieldset className="grid gap-2">
            <legend className="mb-1 text-sm font-semibold">
              Người mua (để trống nếu khách lẻ không lấy hóa đơn)
            </legend>
            {BUYER_FIELDS.map(([key, label]) => (
              <div key={key} className="grid gap-1">
                <Label htmlFor={`einvoice-${key}`}>{label}</Label>
                <Input
                  id={`einvoice-${key}`}
                  value={String(buyer[key] ?? "")}
                  onChange={(e) =>
                    setBuyer((previous) => ({
                      ...previous,
                      [key]: e.target.value,
                    }))
                  }
                />
              </div>
            ))}
          </fieldset>
          {error && (
            <p role="alert" className="text-sm text-danger-fg">
              {error}
            </p>
          )}
          <DialogFooter>
            <Button variant="secondary" onClick={() => setOpen(false)}>
              Để sau
            </Button>
            <Button onClick={issue} disabled={busy}>
              Xác nhận phát hành
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}
