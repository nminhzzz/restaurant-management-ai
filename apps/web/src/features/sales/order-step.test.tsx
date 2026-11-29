import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api-client")>();
  return { ...actual, apiFetch: vi.fn() };
});
import { ApiError, apiFetch } from "@/lib/api-client";
import { OrderStep } from "./order-step";

const fetchMock = apiFetch as unknown as ReturnType<typeof vi.fn>;

const dishes = {
  items: [
    {
      MaMon: 5,
      TenMon: "Phở bò",
      TrangThai: "Hoạt động",
      GiaHienTai: 65000,
      SoSuatKhaDung: 10,
      MaNhomMon: 1,
    },
    {
      MaMon: 6,
      TenMon: "Nem rán",
      TrangThai: "Hoạt động",
      GiaHienTai: null,
      MaNhomMon: 1,
    },
    {
      MaMon: 7,
      TenMon: "Bún chả",
      TrangThai: "Hết nguyên liệu",
      GiaHienTai: 60000,
      MaNhomMon: 1,
    },
    {
      MaMon: 8,
      TenMon: "Gỏi cuốn",
      TrangThai: "Hoạt động",
      GiaHienTai: 30000,
      MaNhomMon: 1,
    },
  ],
};

function route(extra: Record<string, unknown> = {}) {
  const routes: Record<string, unknown> = {
    "/catalog/tables": [{ MaBan: 4, TenBan: "Bàn 04" }],
    "/catalog/dishes": dishes,
    "/catalog/groups": [{ MaNhomMon: 1, TenNhom: "Món chính" }],
    "/sales/holds": { MaGiuCho: 99, SoLuong: 1, DonGia: 65000 },
    ...extra,
  };
  fetchMock.mockImplementation(
    (
      path: string,
      options?: { method?: string; body?: { quantity?: number } },
    ) => {
      if (routes[path] !== undefined) return Promise.resolve(routes[path]);
      if (path.startsWith("/sales/holds")) {
        if (options?.method === "DELETE") return Promise.resolve({});
        return Promise.resolve({
          MaGiuCho: 99,
          SoLuong: options?.body?.quantity ?? 1,
          DonGia: 65000,
        });
      }
      return Promise.resolve(
        Object.entries(routes).find(([p]) => path.startsWith(p))?.[1] ?? {},
      );
    },
  );
}

describe("OrderStep", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  it("shows prices and keeps unpriced and unsellable dishes out of the cart", async () => {
    route();
    render(
      <OrderStep
        tableId={4}
        orderId={null}
        onBack={vi.fn()}
        onSent={vi.fn()}
      />,
    );

    expect(await screen.findByText("65.000 ₫")).toBeInTheDocument();
    expect(screen.getByText("Còn 10 suất")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Nem rán/ })).toBeDisabled();
    expect(screen.getByText("Chưa có giá")).toBeInTheDocument();
    const soldOut = screen.getByRole("button", { name: /Bún chả/ });
    expect(soldOut).toBeDisabled();
    expect(soldOut).toHaveTextContent("Hết nguyên liệu");
  });

  it("totals the cart as dishes are added", async () => {
    route();
    render(
      <OrderStep
        tableId={4}
        orderId={null}
        onBack={vi.fn()}
        onSent={vi.fn()}
      />,
    );
    const tile = await screen.findByRole("button", { name: /Phở bò/ });
    fireEvent.click(tile);
    await vi.waitFor(() =>
      expect(screen.getByTestId("cart-total")).toHaveTextContent("65.000 ₫"),
    );
    fireEvent.click(tile);
    await vi.waitFor(() =>
      expect(screen.getByTestId("cart-total")).toHaveTextContent("130.000 ₫"),
    );
  });

  it("re-reads the remaining servings after a dish is held (TC-SALE-01)", async () => {
    route();
    render(
      <OrderStep
        tableId={4}
        orderId={null}
        onBack={vi.fn()}
        onSent={vi.fn()}
      />,
    );
    const tile = await screen.findByRole("button", { name: /Phở bò/ });
    expect(screen.getByText("Còn 10 suất")).toBeInTheDocument();
    route({
      "/sales/holds": {
        MaGiuCho: 99,
        SoLuong: 1,
        DonGia: 65000,
        SoSuatMon: [
          { MaMon: 5, SoSuatKhaDung: 9, TrangThai: "Hoạt động", PhienBan: 2 },
          // Gỏi cuốn shares an ingredient and runs out.
          {
            MaMon: 8,
            SoSuatKhaDung: 0,
            TrangThai: "Hết nguyên liệu",
            PhienBan: 4,
          },
        ],
      },
    });
    const menuCalls = () =>
      fetchMock.mock.calls.filter(([p]) => p.startsWith("/catalog/dishes"))
        .length;
    const before = menuCalls();
    fireEvent.click(tile);
    expect(await screen.findByText("Còn 9 suất")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Gỏi cuốn/ })).toBeDisabled();
    // Handoff 2026-11-28: the reply carries the counts; nothing on the menu is re-read.
    expect(menuCalls()).toBe(before);
  });

  it("ignores a count older than the one on screen", async () => {
    route({
      "/catalog/dishes/portions": [
        { MaMon: 5, SoSuatKhaDung: 7, TrangThai: "Hoạt động", PhienBan: 5 },
      ],
      "/sales/holds": {
        MaGiuCho: 99,
        SoLuong: 1,
        DonGia: 65000,
        SoSuatMon: [
          { MaMon: 5, SoSuatKhaDung: 9, TrangThai: "Hoạt động", PhienBan: 3 },
        ],
      },
    });
    render(
      <OrderStep
        tableId={4}
        orderId={null}
        onBack={vi.fn()}
        onSent={vi.fn()}
      />,
    );
    const tile = await screen.findByRole("button", { name: /Phở bò/ });
    // A failed hold re-reads the stored counts at once.
    fetchMock.mockImplementationOnce(() =>
      Promise.reject(
        new ApiError(422, "business_rule", "Không đủ nguyên liệu"),
      ),
    );
    fireEvent.click(tile);
    expect(await screen.findByText("Còn 7 suất")).toBeInTheDocument();
    fireEvent.click(tile);
    await vi.waitFor(() =>
      expect(screen.getByTestId("cart-total")).toHaveTextContent("65.000 ₫"),
    );
    expect(screen.getByText("Còn 7 suất")).toBeInTheDocument();
  });

  it("creates a new dine-in order and moves on to payment", async () => {
    const onSent = vi.fn();
    route({
      "/sales/orders": { MaOrder: 42, MaOrderHienThi: "ORD-42", rejected: [] },
    });
    render(
      <OrderStep tableId={4} orderId={null} onBack={vi.fn()} onSent={onSent} />,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Phở bò/ }));
    await vi.waitFor(() =>
      expect(screen.getByTestId("cart-total")).toHaveTextContent("65.000 ₫"),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Gửi bếp & thanh toán" }),
    );

    await vi.waitFor(() => expect(onSent).toHaveBeenCalledWith(42, "pay"));
    expect(fetchMock).toHaveBeenCalledWith(
      "/sales/orders",
      expect.objectContaining({
        method: "POST",
        body: expect.objectContaining({ MaBan: 4, LoaiDon: "Tại chỗ" }),
      }),
    );
  });

  it("opens a new order for guests still seated after paying", async () => {
    const onSent = vi.fn();
    route({
      "/sales/orders": { MaOrder: 51, MaOrderHienThi: "ORD-51", rejected: [] },
    });
    render(
      <OrderStep
        tableId={4}
        orderId={null}
        afterOrderId={50}
        onBack={vi.fn()}
        onSent={onSent}
      />,
    );
    expect(
      await screen.findByText("Tạo order mới cho bàn này"),
    ).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: /Phở bò/ }));
    await vi.waitFor(() =>
      expect(screen.getByTestId("cart-total")).toHaveTextContent("65.000 ₫"),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Gửi bếp & thanh toán" }),
    );

    await vi.waitFor(() => expect(onSent).toHaveBeenCalledWith(51, "pay"));
    expect(fetchMock).toHaveBeenCalledWith(
      "/sales/holds",
      expect.objectContaining({
        body: expect.objectContaining({
          table_id: 4,
          order_id: null,
          paid_order_id: 50,
        }),
      }),
    );
    expect(fetchMock).toHaveBeenCalledWith(
      "/sales/orders",
      expect.objectContaining({
        body: expect.objectContaining({ MaBan: 4, MaOrderDaThanhToan: 50 }),
      }),
    );
    expect(
      window.sessionStorage.getItem("sales-selection:after-50"),
    ).toBeNull();
  });

  it("does not offer a price confirmation when the table changed meanwhile", async () => {
    route();
    const confirm = vi.spyOn(window, "confirm");
    const base = fetchMock.getMockImplementation() as (
      path: string,
      options?: unknown,
    ) => Promise<unknown>;
    fetchMock.mockImplementation((path: string, options?: unknown) =>
      path === "/sales/orders"
        ? Promise.reject(
            new ApiError(
              422,
              "BUSINESS_RULE_VIOLATION",
              "Bàn đã thay đổi. Vui lòng tải lại sơ đồ bàn.",
            ),
          )
        : base(path, options),
    );
    render(
      <OrderStep
        tableId={4}
        orderId={null}
        afterOrderId={50}
        onBack={vi.fn()}
        onSent={vi.fn()}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Phở bò/ }));
    await vi.waitFor(() =>
      expect(screen.getByTestId("cart-total")).toHaveTextContent("65.000 ₫"),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Gửi bếp & thanh toán" }),
    );

    expect(await screen.findByText(/Bàn đã thay đổi/)).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
    confirm.mockRestore();
  });

  it("holds ingredients before sending an order", async () => {
    const onSent = vi.fn();
    route({
      "/sales/orders": { MaOrder: 43, MaOrderHienThi: "ORD-43", rejected: [] },
    });
    render(
      <OrderStep tableId={4} orderId={null} onBack={vi.fn()} onSent={onSent} />,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Phở bò/ }));
    await vi.waitFor(() =>
      expect(screen.getByTestId("cart-total")).toHaveTextContent("65.000 ₫"),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Gửi bếp & thanh toán" }),
    );

    await vi.waitFor(() => expect(onSent).toHaveBeenCalledWith(43, "pay"));
    expect(fetchMock).toHaveBeenCalledWith(
      "/sales/holds",
      expect.objectContaining({
        method: "POST",
        body: expect.objectContaining({
          table_id: 4,
          dish_id: 5,
          quantity: 1,
        }),
      }),
    );
    expect(fetchMock).toHaveBeenCalledWith(
      "/sales/orders",
      expect.objectContaining({
        body: expect.objectContaining({
          lines: [expect.objectContaining({ MaMon: 5, hold_id: 99 })],
        }),
      }),
    );
  });

  it("keeps the note of a held line on the server once the field is left", async () => {
    route({});
    render(
      <OrderStep
        tableId={4}
        orderId={null}
        onBack={vi.fn()}
        onSent={vi.fn()}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Phở bò/ }));
    const note = await screen.findByLabelText("Ghi chú Phở bò");

    fireEvent.change(note, { target: { value: " không hành " } });
    fireEvent.blur(note);

    // TC-SALE-26: only the note is sent, so the hold's quantity and deadline are untouched.
    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/sales/holds/99", {
        method: "PATCH",
        body: { note: "không hành" },
      }),
    );
  });

  it("adds lines to an open order instead of creating one", async () => {
    const onSent = vi.fn();
    route({
      "/sales/orders/142/lines": { MaChiTietOrder: 9 },
      "/sales/orders/142": {
        MaOrder: 142,
        MaOrderHienThi: "ORD-142",
        TrangThai: "Đang mở",
        ThoiDiemTao: "2026-09-26T14:32:00",
        lines: [
          {
            MaChiTietOrder: 1,
            MaMon: 5,
            SoLuong: 2,
            DonGia: 65000,
            TrangThai: "Chờ làm",
          },
        ],
      },
    });
    render(
      <OrderStep tableId={4} orderId={142} onBack={vi.fn()} onSent={onSent} />,
    );

    expect(await screen.findByText("Đã gửi bếp")).toBeInTheDocument();
    expect(screen.getByText(/mở 14:32/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Phở bò/ }));
    await vi.waitFor(() =>
      expect(screen.getByTestId("cart-total")).toHaveTextContent("195.000 ₫"),
    );
    fireEvent.click(screen.getByRole("button", { name: "Gửi bếp" }));

    await vi.waitFor(() => expect(onSent).toHaveBeenCalledWith(142, "floor"));
    expect(fetchMock).toHaveBeenCalledWith(
      "/sales/orders/142/lines/bulk",
      expect.objectContaining({
        method: "POST",
        body: {
          XacNhanHetHan: false,
          lines: [
            expect.objectContaining({
              dish_id: 5,
              quantity: 1,
              note: null,
              hold_id: 99,
              request_line_id: expect.any(String),
            }),
          ],
        },
      }),
    );
  });

  it("keeps the whole cart when a bulk add-more request fails", async () => {
    const onSent = vi.fn();
    const routes: Record<string, unknown> = {
      "/catalog/tables": [{ MaBan: 4, TenBan: "Bàn 04" }],
      "/catalog/dishes": dishes,
      "/catalog/groups": [{ MaNhomMon: 1, TenNhom: "Món chính" }],
      "/sales/orders/142": {
        MaOrder: 142,
        MaOrderHienThi: "ORD-142",
        TrangThai: "Đang mở",
        lines: [
          {
            MaChiTietOrder: 1,
            MaMon: 5,
            SoLuong: 2,
            DonGia: 65000,
            TrangThai: "Chờ làm",
          },
        ],
      },
    };
    fetchMock.mockImplementation((path: string) => {
      if (path === "/sales/orders/142/lines/bulk") {
        return Promise.reject(
          new ApiError(409, "OUT_OF_STOCK", "Hết nguyên liệu."),
        );
      }
      return Promise.resolve(
        Object.entries(routes).find(([p]) => path.startsWith(p))?.[1] ?? {},
      );
    });

    render(
      <OrderStep tableId={4} orderId={142} onBack={vi.fn()} onSent={onSent} />,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Phở bò/ }));
    await vi.waitFor(() =>
      expect(screen.getByLabelText("Số lượng Phở bò")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: /Gỏi cuốn/ }));
    await vi.waitFor(() =>
      expect(screen.getByLabelText("Số lượng Gỏi cuốn")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Gửi bếp" }));

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(onSent).not.toHaveBeenCalled();
    // FR-SALE-03: the whole batch fails, so both lines stay in the cart.
    expect(screen.getByLabelText("Số lượng Phở bò")).toBeInTheDocument();
    expect(screen.getByLabelText("Số lượng Gỏi cuốn")).toBeInTheDocument();
    // sent (130.000) + unsent Phở bò (65.000) + unsent Gỏi cuốn (30.000)
    expect(screen.getByTestId("cart-total")).toHaveTextContent("225.000 ₫");
  });

  it("creates a takeaway order when there is no table", async () => {
    route({
      "/sales/orders": { MaOrder: 50, MaOrderHienThi: "ORD-50", rejected: [] },
    });
    render(
      <OrderStep
        tableId={null}
        orderId={null}
        onBack={vi.fn()}
        onSent={vi.fn()}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Phở bò/ }));
    await vi.waitFor(() =>
      expect(screen.getByTestId("cart-total")).toHaveTextContent("65.000 ₫"),
    );
    fireEvent.click(screen.getByRole("button", { name: "Gửi bếp" }));
    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/sales/orders",
        expect.objectContaining({
          body: expect.objectContaining({ MaBan: null, LoaiDon: "Mang về" }),
        }),
      ),
    );
  });

  it("restores the draft cart and its selection code when the screen reopens", async () => {
    window.sessionStorage.setItem("sales-selection:table-4", "sel-existing");
    fetchMock.mockImplementation((path: string) => {
      if (path.startsWith("/sales/holds?")) {
        return Promise.resolve([
          {
            MaGiuCho: 77,
            MaLuotChon: "sel-existing",
            MaMon: 5,
            TenMon: "Phở bò",
            SoLuong: 2,
            GhiChu: "ít cay",
            DonGia: 65000,
            TrangThai: "Đang giữ",
          },
        ]);
      }
      if (path.startsWith("/catalog/tables")) {
        return Promise.resolve([{ MaBan: 4, TenBan: "Bàn 04" }]);
      }
      if (path.startsWith("/catalog/dishes")) return Promise.resolve(dishes);
      if (path.startsWith("/catalog/groups")) {
        return Promise.resolve([{ MaNhomMon: 1, TenNhom: "Món chính" }]);
      }
      return Promise.resolve({});
    });

    render(
      <OrderStep
        tableId={4}
        orderId={null}
        onBack={vi.fn()}
        onSent={vi.fn()}
      />,
    );

    expect(await screen.findByLabelText("Số lượng Phở bò")).toHaveValue(2);
    expect(screen.getByLabelText("Ghi chú Phở bò")).toHaveValue("ít cay");
    expect(screen.getByTestId("cart-total")).toHaveTextContent("130.000 ₫");
    expect(fetchMock).toHaveBeenCalledWith(
      "/sales/holds?selection_code=sel-existing&include_expired=true",
    );
  });

  it("cancels the whole draft selection without touching lines already sent", async () => {
    route({
      "/sales/holds/release": { released: 1 },
      "/sales/orders/142": {
        MaOrder: 142,
        MaOrderHienThi: "ORD-142",
        TrangThai: "Đang mở",
        lines: [
          {
            MaChiTietOrder: 1,
            MaMon: 5,
            SoLuong: 2,
            DonGia: 65000,
            TrangThai: "Chờ làm",
          },
        ],
      },
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);

    render(
      <OrderStep tableId={4} orderId={142} onBack={vi.fn()} onSent={vi.fn()} />,
    );
    expect(await screen.findByText("Đã gửi bếp")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Phở bò/ }));
    await vi.waitFor(() =>
      expect(screen.getByLabelText("Số lượng Phở bò")).toBeInTheDocument(),
    );

    fireEvent.click(screen.getByRole("button", { name: "Hủy lượt chọn" }));

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/sales/holds/release",
        expect.objectContaining({
          method: "POST",
          body: expect.objectContaining({ order_id: 142 }),
        }),
      ),
    );
    await vi.waitFor(() =>
      expect(
        screen.queryByLabelText("Số lượng Phở bò"),
      ).not.toBeInTheDocument(),
    );
    // The two portions already sent to the kitchen remain on the order.
    expect(screen.getByText("Đã gửi bếp")).toBeInTheDocument();
  });

  it("does not poll while the first load is pending, so a slow failure still shows the error", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      let fail: (reason: Error) => void = () => {};
      fetchMock.mockImplementation((path: string) =>
        path === "/catalog/tables"
          ? new Promise((_, reject) => {
              fail = reject;
            })
          : Promise.resolve({}),
      );
      render(
        <OrderStep
          tableId={4}
          orderId={null}
          onBack={vi.fn()}
          onSent={vi.fn()}
        />,
      );
      await act(async () => {
        vi.advanceTimersByTime(6000);
      });
      const tableCalls = () =>
        fetchMock.mock.calls.filter(([p]) => p === "/catalog/tables").length;
      expect(tableCalls()).toBe(1);
      await act(async () => {
        fail(new Error("timeout"));
      });
      expect(await screen.findByRole("alert")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("polls only the stored counts every 5 seconds and keeps the cart and search", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      route();
      render(
        <OrderStep
          tableId={4}
          orderId={null}
          onBack={vi.fn()}
          onSent={vi.fn()}
        />,
      );
      fireEvent.click(await screen.findByRole("button", { name: /Phở bò/ }));
      await vi.waitFor(() =>
        expect(screen.getByTestId("cart-total")).toHaveTextContent("65.000 ₫"),
      );
      fireEvent.change(screen.getByLabelText("Tìm món"), {
        target: { value: "phở" },
      });
      const calls = (path: string) =>
        fetchMock.mock.calls.filter(([p]) => p === path).length;
      const tablesBefore = calls("/catalog/tables");
      const pollsBefore = calls("/catalog/dishes/portions");

      await act(async () => {
        vi.advanceTimersByTime(5000);
      });
      expect(calls("/catalog/dishes/portions")).toBe(pollsBefore + 1);
      expect(calls("/catalog/tables")).toBe(tablesBefore);
      expect(calls("/catalog/dishes?size=200")).toBe(1);

      // A dish added elsewhere changes the polled id set: only then is the menu re-read.
      route({
        "/catalog/dishes/portions": [5, 6, 7, 8, 9].map((MaMon) => ({
          MaMon,
          SoSuatKhaDung: 3,
          TrangThai: "Hoạt động",
          PhienBan: 1,
        })),
      });
      await act(async () => {
        vi.advanceTimersByTime(5000);
      });
      await vi.waitFor(() => expect(calls("/catalog/dishes?size=200")).toBe(2));
      expect(screen.getByLabelText("Tìm món")).toHaveValue("phở");
      expect(screen.getByTestId("cart-total")).toHaveTextContent("65.000 ₫");
    } finally {
      vi.useRealTimers();
    }
  });
});
