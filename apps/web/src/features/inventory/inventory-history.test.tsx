import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { InventoryHistory } from "./inventory-history";

vi.mock("@/lib/api-client", () => ({ apiFetch: vi.fn() }));
import { apiFetch } from "@/lib/api-client";

const fetchMock = apiFetch as unknown as ReturnType<typeof vi.fn>;

afterEach(cleanup);

describe("inventory history", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("shows lot receipt and expiry dates as dd/mm/yyyy, not raw ISO (PH-06)", async () => {
    fetchMock.mockResolvedValue({
      items: [
        {
          MaLoNguyenLieu: 7,
          MaNguyenLieu: 1,
          TenNguyenLieu: "Thịt bò",
          DonViTinh: "kg",
          NgayNhap: "2026-11-10T18:57:13.171000",
          HanSuDung: "2026-11-13",
          SoLuongConLai: 5,
          SoLuongGiu: 0,
          SoLuongKhaDung: 5,
          TrangThai: "Còn hạn",
        },
      ],
      total: 1,
    });

    render(<InventoryHistory ingredientId={1} />);

    expect(await screen.findByText(/10\/11\/2026/)).toBeInTheDocument();
    expect(screen.getByText("13/11/2026")).toBeInTheDocument();
    expect(screen.queryByText(/2026-11-10T/)).not.toBeInTheDocument();
  });

  it("has no manual refresh button", async () => {
    fetchMock.mockResolvedValue({ items: [], total: 0 });
    render(<InventoryHistory ingredientId={1} />);
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(
      screen.queryByRole("button", { name: "Làm mới" }),
    ).not.toBeInTheDocument();
  });

  it("lists the newest lots first and flips to oldest first from the header", async () => {
    fetchMock.mockResolvedValue({ items: [], total: 0 });
    render(<InventoryHistory />);
    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenLastCalledWith(
        "/inventory/lots?page=1&page_size=20&sort=newest",
      ),
    );

    fireEvent.click(await screen.findByRole("button", { name: /Ngày nhập/ }));

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenLastCalledWith(
        "/inventory/lots?page=1&page_size=20&sort=oldest",
      ),
    );
  });

  it("filters lots by ingredient name, received date and expiry date", async () => {
    fetchMock.mockResolvedValue({ items: [], total: 0 });
    render(<InventoryHistory />);

    fireEvent.change(await screen.findByLabelText("Tìm nguyên liệu"), {
      target: { value: " sữa " },
    });
    fireEvent.change(screen.getByLabelText("Ngày nhập từ ngày"), {
      target: { value: "2026-11-01" },
    });
    fireEvent.change(screen.getByLabelText("Ngày nhập đến ngày"), {
      target: { value: "2026-11-30" },
    });
    fireEvent.change(screen.getByLabelText("Hạn dùng từ ngày"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.change(screen.getByLabelText("Hạn dùng đến ngày"), {
      target: { value: "2026-12-31" },
    });

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenLastCalledWith(
        "/inventory/lots?page=1&page_size=20&search=s%E1%BB%AFa&received_from=2026-11-01&received_to=2026-11-30&expiry_from=2026-12-01&expiry_to=2026-12-31&sort=newest",
      ),
    );
  });

  it("filters the ledger by receipt id and ingredient name", async () => {
    fetchMock.mockResolvedValue({ items: [], total: 0 });
    render(<InventoryHistory />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Lịch sử nhập, xuất và hoàn" }),
    );

    fireEvent.change(await screen.findByLabelText("Mã phiếu nhập"), {
      target: { value: "12" },
    });
    fireEvent.change(screen.getByLabelText("Tìm nguyên liệu"), {
      target: { value: "gạo" },
    });

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenLastCalledWith(
        "/inventory/movements?page=1&page_size=20&search=g%E1%BA%A1o&receipt_id=12",
      ),
    );
  });

  it("hides the name search inside one ingredient's history", async () => {
    fetchMock.mockResolvedValue({ items: [], total: 0 });
    render(<InventoryHistory ingredientId={1} />);
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(screen.queryByLabelText("Tìm nguyên liệu")).not.toBeInTheDocument();
  });
});
