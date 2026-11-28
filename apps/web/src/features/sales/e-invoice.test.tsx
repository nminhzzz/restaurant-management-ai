import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api-client")>();
  return { ...actual, apiFetch: vi.fn(), apiFetchBlob: vi.fn() };
});
import { apiFetch, apiFetchBlob } from "@/lib/api-client";
import { EInvoicePanel, type EInvoice } from "./e-invoice";

const fetchMock = apiFetch as unknown as ReturnType<typeof vi.fn>;
const blobMock = apiFetchBlob as unknown as ReturnType<typeof vi.fn>;

const content: EInvoice["NoiDung"] = {
  ThueSuat: "8",
  lines: [
    {
      STT: 1,
      TenMon: "Gà rang",
      SoLuong: 2,
      ThanhTienChuaThue: "148148",
      ThanhTien: "160000",
    },
    {
      STT: 2,
      TenMon: "Cơm",
      SoLuong: 1,
      ThanhTienChuaThue: "18519",
      ThanhTien: "20000",
    },
  ],
  TongTienChuaThue: "166667",
  TongTienThue: "13333",
  TongTien: "180000",
};

function state(patch: Partial<EInvoice>): EInvoice {
  return {
    TrangThai: "Chưa phát hành",
    ThuNghiem: true,
    MauSo: null,
    KyHieu: null,
    SoHoaDon: null,
    ThoiDiemPhatHanh: null,
    MaTraCuu: null,
    Loi: null,
    CoPdf: false,
    NoiDung: content,
    ...patch,
  };
}

const issued = state({
  TrangThai: "Đã phát hành",
  MauSo: "1",
  KyHieu: "C26TSB",
  SoHoaDon: "00000012",
  CoPdf: true,
});

describe("EInvoicePanel", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("opens the popup after payment and issues only on confirmation", async () => {
    fetchMock.mockImplementation(
      (path: string, options?: { method?: string }) =>
        Promise.resolve(options?.method === "POST" ? issued : state({})),
    );
    render(<EInvoicePanel orderId={7} autoOpen />);

    expect(
      await screen.findByRole("dialog", { name: "Phát hành hóa đơn điện tử" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Môi trường thử nghiệm/)).toBeInTheDocument();
    expect(screen.getByText("180.000 ₫")).toBeInTheDocument();
    // Opening the popup sent nothing.
    expect(fetchMock).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Xác nhận phát hành" }));

    expect(await screen.findByText("C26TSB / 00000012")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith("/sales/orders/7/e-invoice", {
      method: "POST",
      body: { NguoiMua: null },
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("sends only the buyer fields the cashier filled in", async () => {
    fetchMock.mockImplementation(
      (path: string, options?: { method?: string }) =>
        Promise.resolve(options?.method === "POST" ? issued : state({})),
    );
    render(<EInvoicePanel orderId={7} />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    fireEvent.click(
      await screen.findByRole("button", { name: "Phát hành hóa đơn điện tử" }),
    );
    fireEvent.change(screen.getByLabelText("Tên đơn vị"), {
      target: { value: "Công ty A" },
    });
    fireEvent.change(screen.getByLabelText("Mã số thuế"), {
      target: { value: "0101234567" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Xác nhận phát hành" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/sales/orders/7/e-invoice", {
        method: "POST",
        body: { NguoiMua: { TenDonVi: "Công ty A", MaSoThue: "0101234567" } },
      }),
    );
  });

  it("opens the issued PDF in a new tab, the same file on every print", async () => {
    fetchMock.mockResolvedValue(issued);
    const tab = { location: { href: "" }, close: vi.fn() };
    const open = vi
      .spyOn(window, "open")
      .mockReturnValue(tab as unknown as Window);
    blobMock.mockResolvedValue(new Blob(["%PDF"], { type: "application/pdf" }));
    URL.createObjectURL = vi.fn(() => "blob:hoa-don");
    URL.revokeObjectURL = vi.fn();
    render(<EInvoicePanel orderId={7} />);

    const view = await screen.findByRole("button", {
      name: "Xem/In hóa đơn điện tử",
    });
    fireEvent.click(view);
    await waitFor(() => expect(tab.location.href).toBe("blob:hoa-don"));
    fireEvent.click(view);

    expect(open).toHaveBeenCalledWith("", "_blank");
    await waitFor(() => expect(blobMock).toHaveBeenCalledTimes(2));
    expect(blobMock).toHaveBeenCalledWith("/sales/orders/7/e-invoice/pdf");
    // Reprinting never issues again.
    expect(
      fetchMock.mock.calls.filter(
        ([, options]) => (options as { method?: string })?.method === "POST",
      ),
    ).toHaveLength(0);
  });

  it("offers Thử lại after a refusal and Kiểm tra trạng thái after a lost reply", async () => {
    fetchMock.mockResolvedValueOnce(
      state({ TrangThai: "Phát hành lỗi", Loi: "Sandbox từ chối." }),
    );
    fetchMock.mockResolvedValueOnce(state({ TrangThai: "Chưa rõ kết quả" }));
    fetchMock.mockResolvedValueOnce(issued);
    render(<EInvoicePanel orderId={7} autoOpen />);

    expect(await screen.findByText("Sandbox từ chối.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "Kiểm tra trạng thái" }),
    );

    expect(await screen.findByText("C26TSB / 00000012")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      "/sales/orders/7/e-invoice/check",
      expect.objectContaining({ method: "POST" }),
    );
  });
});
