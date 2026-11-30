"use client";

import { ChefHat } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  StatusBadge,
} from "@/components/page-states";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import { useAction } from "@/lib/use-action";
import { useResource } from "@/lib/use-resource";

export type KitchenLine = {
  MaChiTietOrder: number;
  MaMon: number;
  TenMon?: string | null;
  SoLuong: number;
  GhiChu?: string | null;
  ThoiDiemGui?: string | null;
  TrangThai: string;
};

export type KitchenOrder = {
  MaOrder: number;
  MaOrderHienThi?: string | null;
  MaBan?: number | null;
  TenBan?: string | null;
  LoaiDon?: string | null;
  TrangThaiOrder?: string | null;
  GuiLuc?: string | null;
  lines: KitchenLine[];
};

export const KITCHEN_POLL_MS = 5000;

// Only these two steps are the kitchen's; anything else (finished, cancelled, or the
// legacy "Đã xác nhận xong"/"Đã phục vụ") shows its status without a button.
const NEXT_STEP: Record<string, { to: string; label: string }> = {
  "Chờ làm": { to: "Đang chế biến", label: "Bắt đầu chế biến" },
  "Đang chế biến": { to: "Hoàn thành", label: "Hoàn thành" },
};

function clock(value: string | null | undefined): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("vi-VN", {
    hour: "2-digit",
    minute: "2-digit",
  });
}

const loadQueue = () =>
  apiFetch<{ items: KitchenOrder[] }>("/sales/kitchen").then(
    (body) => body.items,
  );

export function KitchenBoard() {
  const queue = useResource(loadQueue);
  const action = useAction();
  const [busyLine, setBusyLine] = useState<number | null>(null);
  const { refresh } = queue;

  useEffect(() => {
    const id = setInterval(refresh, KITCHEN_POLL_MS);
    return () => clearInterval(id);
  }, [refresh]);

  const advance = useCallback(
    async (order: KitchenOrder, line: KitchenLine) => {
      const step = NEXT_STEP[line.TrangThai];
      if (!step) return;
      setBusyLine(line.MaChiTietOrder);
      await action.run(
        () =>
          apiFetch(
            `/sales/orders/${order.MaOrder}/lines/${line.MaChiTietOrder}/status`,
            { method: "PATCH", body: { to: step.to } },
          ),
        `${line.TenMon ?? "Món"}: ${step.to}.`,
      );
      // Another screen may have moved the line first; either way show the server state.
      setBusyLine(null);
      refresh();
    },
    [action, refresh],
  );

  return (
    <div className="space-y-5">
      <PageHeader
        title="Bếp"
        description="Món đã gửi, lượt gửi cũ ở trước. Danh sách tự cập nhật."
      />
      {queue.status === "loading" && <LoadingState rows={4} />}
      {queue.status === "error" && (
        <ErrorState message={queue.message} onRetry={queue.reload} />
      )}
      {queue.status === "ready" && queue.data.length === 0 && (
        <EmptyState
          icon={ChefHat}
          title="Chưa có món cần làm"
          description="Món thu ngân vừa gửi sẽ hiện ở đây."
        />
      )}
      {queue.status === "ready" && queue.data.length > 0 && (
        <div className="grid items-start gap-4 md:grid-cols-2 xl:grid-cols-3">
          {queue.data.map((order) => (
            <section
              key={order.MaOrder}
              aria-label={`Order ${order.MaOrderHienThi ?? order.MaOrder}`}
              className="rounded-container border border-border bg-surface"
            >
              <header className="flex items-baseline justify-between gap-2 border-b border-border px-4 py-3">
                <h2 className="text-base font-bold">
                  {order.TenBan ?? "Mang về"}
                </h2>
                <p className="font-mono text-xs text-subtle">
                  {order.MaOrderHienThi ?? `#${order.MaOrder}`} · gửi{" "}
                  {clock(order.GuiLuc)}
                </p>
              </header>
              <ul className="divide-y divide-border">
                {order.lines.map((line) => {
                  const step = NEXT_STEP[line.TrangThai];
                  return (
                    <li
                      key={line.MaChiTietOrder}
                      className={cn(
                        "grid gap-2 px-4 py-3",
                        !step && "text-muted",
                      )}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <p className="font-semibold">
                            <span className="tabular-nums">
                              {line.SoLuong}×
                            </span>{" "}
                            {line.TenMon ?? `Món #${line.MaMon}`}
                          </p>
                          {line.GhiChu && (
                            <p className="text-sm">Ghi chú: {line.GhiChu}</p>
                          )}
                          <p className="text-xs text-subtle">
                            Gửi {clock(line.ThoiDiemGui)}
                          </p>
                        </div>
                        <StatusBadge status={line.TrangThai} />
                      </div>
                      {step && (
                        <Button
                          size="pos"
                          variant={
                            step.to === "Hoàn thành" ? "primary" : "secondary"
                          }
                          disabled={busyLine === line.MaChiTietOrder}
                          onClick={() => advance(order, line)}
                        >
                          {step.label}
                        </Button>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
