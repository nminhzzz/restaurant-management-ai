"use client";

import { CircleCheck, Plus } from "lucide-react";
import { useCallback } from "react";

import { ErrorState, LoadingState } from "@/components/page-states";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api-client";
import { formatVnd } from "@/lib/format";
import { useResource } from "@/lib/use-resource";

import { EInvoicePanel } from "./e-invoice";

type Invoice = {
  SoHoaDon: string;
  MaOrderHienThi?: string | null;
  PhuongThucThanhToan?: string | null;
  TongTien: number;
};

export function DoneStep({
  orderId,
  change,
  onFinish,
  onAddMore,
}: {
  orderId: number;
  change: number | null;
  onFinish: () => void;
  /** Guests still seated order again: a new order for the same table (handoff 2026-11-29). */
  onAddMore?: () => void;
}) {
  const fetcher = useCallback(
    () => apiFetch<Invoice>(`/sales/orders/${orderId}/invoice`),
    [orderId],
  );
  const invoice = useResource(fetcher);

  if (invoice.status === "loading") return <LoadingState rows={3} />;
  if (invoice.status === "error")
    return <ErrorState message={invoice.message} onRetry={invoice.reload} />;

  const data = invoice.data;
  return (
    <section className="mx-auto grid max-w-lg justify-items-center gap-4 rounded-container border border-border bg-surface p-7 text-center">
      <span className="grid size-14 place-items-center rounded-container bg-success-subtle text-success-fg">
        <CircleCheck className="size-7" aria-hidden />
      </span>
      <h2 className="text-2xl font-bold tracking-tight">Đã thanh toán</h2>
      <dl className="grid w-full grid-cols-[auto_1fr] gap-x-4 gap-y-2 rounded-control bg-surface-sunken p-4 text-left">
        <dt className="text-muted">Số hoá đơn</dt>
        <dd className="text-right font-mono font-semibold">{data.SoHoaDon}</dd>
        {data.MaOrderHienThi && (
          <>
            <dt className="text-muted">Order</dt>
            <dd className="text-right font-mono font-semibold">
              {data.MaOrderHienThi}
            </dd>
          </>
        )}
        <dt className="text-muted">Phương thức</dt>
        <dd className="text-right font-semibold">
          {data.PhuongThucThanhToan ?? "—"}
        </dd>
        <dt className="text-muted">Tổng tiền</dt>
        <dd className="text-right font-semibold tabular-nums">
          {formatVnd(data.TongTien)}
        </dd>
        {change !== null && (
          <>
            <dt className="text-muted">Tiền thối</dt>
            <dd className="text-right font-semibold tabular-nums">
              {formatVnd(change)}
            </dd>
          </>
        )}
      </dl>
      {/* Handoff 2026-11-28: the guest's document is the electronic invoice; the
          internal invoice is no longer printed from here. */}
      <EInvoicePanel orderId={orderId} autoOpen />
      <div className="grid w-full gap-2 sm:grid-cols-2">
        {onAddMore && (
          <Button
            size="pos"
            variant="secondary"
            onClick={onAddMore}
            title="Tạo order mới cho bàn này"
          >
            <Plus />
            Thêm món
          </Button>
        )}
        <Button
          size="pos"
          onClick={onFinish}
          className={onAddMore ? undefined : "sm:col-span-2"}
        >
          Về sơ đồ bàn
        </Button>
      </div>
      {onAddMore && (
        <p className="text-xs text-muted">
          Thêm món tạo order mới cho bàn này; hoá đơn vừa thu giữ nguyên.
        </p>
      )}
    </section>
  );
}
