import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api-client")>();
  return { ...actual, apiFetch: vi.fn() };
});
import { apiFetch } from "@/lib/api-client";
import {
  KITCHEN_POLL_MS,
  KitchenBoard,
  type KitchenOrder,
} from "./kitchen-board";

const api = apiFetch as unknown as ReturnType<typeof vi.fn>;

function order(lines: KitchenOrder["lines"]): KitchenOrder {
  return {
    MaOrder: 7,
    MaOrderHienThi: "ORD-007",
    MaBan: 3,
    TenBan: "Bàn 3",
    GuiLuc: "2026-11-29T11:30:00",
    lines,
  };
}

const waiting = {
  MaChiTietOrder: 70,
  MaMon: 1,
  TenMon: "Phở bò",
  SoLuong: 3,
  GhiChu: "ít hành",
  ThoiDiemGui: "2026-11-29T11:30:00",
  TrangThai: "Chờ làm",
};

afterEach(() => {
  api.mockReset();
  vi.useRealTimers();
});

describe("KitchenBoard", () => {
  it("shows each sent line with one button for its next step only", async () => {
    api.mockResolvedValue({
      items: [
        order([
          waiting,
          {
            ...waiting,
            MaChiTietOrder: 71,
            TenMon: "Cơm rang",
            GhiChu: null,
            TrangThai: "Đang chế biến",
          },
          {
            ...waiting,
            MaChiTietOrder: 72,
            TenMon: "Trà đá",
            GhiChu: null,
            TrangThai: "Hoàn thành",
          },
          {
            ...waiting,
            MaChiTietOrder: 73,
            TenMon: "Nem",
            GhiChu: null,
            TrangThai: "Đã hủy",
          },
          {
            ...waiting,
            MaChiTietOrder: 74,
            TenMon: "Chả",
            GhiChu: null,
            TrangThai: "Đã phục vụ",
          },
        ]),
      ],
    });
    render(<KitchenBoard />);

    const card = await screen.findByRole("region", { name: "Order ORD-007" });
    expect(within(card).getByText("Bàn 3")).toBeInTheDocument();
    expect(within(card).getByText("Ghi chú: ít hành")).toBeInTheDocument();
    expect(
      within(card)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["Bắt đầu chế biến", "Hoàn thành"]);
    expect(within(card).getByText("Đã hủy")).toBeInTheDocument();
  });

  it("says when nothing is waiting", async () => {
    api.mockResolvedValueOnce({ items: [] });
    render(<KitchenBoard />);
    expect(await screen.findByText("Chưa có món cần làm")).toBeInTheDocument();
  });

  it("moves a line to its next step on the right order and reloads", async () => {
    api
      .mockResolvedValueOnce({ items: [order([waiting])] })
      .mockResolvedValueOnce({ MaChiTietOrder: 70, TrangThai: "Đang chế biến" })
      .mockResolvedValueOnce({
        items: [order([{ ...waiting, TrangThai: "Đang chế biến" }])],
      });
    render(<KitchenBoard />);

    fireEvent.click(
      await screen.findByRole("button", { name: "Bắt đầu chế biến" }),
    );

    expect(
      await screen.findByRole("button", { name: "Hoàn thành" }),
    ).toBeInTheDocument();
    expect(api).toHaveBeenCalledWith("/sales/orders/7/lines/70/status", {
      method: "PATCH",
      body: { to: "Đang chế biến" },
    });
  });

  it("refreshes the queue on its own", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    api
      .mockResolvedValueOnce({ items: [] })
      .mockResolvedValueOnce({ items: [order([waiting])] });
    render(<KitchenBoard />);
    await screen.findByText("Chưa có món cần làm");

    await act(async () => {
      vi.advanceTimersByTime(KITCHEN_POLL_MS);
    });

    expect(await screen.findByText(/Phở bò/)).toBeInTheDocument();
    expect(api).toHaveBeenNthCalledWith(2, "/sales/kitchen");
  });
});
