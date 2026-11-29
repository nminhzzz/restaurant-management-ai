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

  it("keeps the popup short for retail and sends just the email", async () => {
    fetchMock.mockImplementation(
      (path: string, options?: { method?: string }) =>
        Promise.resolve(options?.method === "POST" ? issued : state({})),
    );
    render(<EInvoicePanel orderId={7} />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    fireEvent.click(
      await screen.findByRole("button", { name: "Phát hành hóa đơn điện tử" }),
    );
    expect(screen.queryByLabelText("Mã số thuế")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Email nhận hóa đơn/), {
      target: { value: " khach@example.com " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Xác nhận phát hành" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/sales/orders/7/e-invoice", {
        method: "POST",
        body: { NguoiMua: { Email: "khach@example.com" } },
      }),
    );
  });

  it("asks for the company name, tax code and address before issuing", async () => {
    fetchMock.mockImplementation(
      (path: string, options?: { method?: string }) =>
        Promise.resolve(options?.method === "POST" ? issued : state({})),
    );
    render(<EInvoicePanel orderId={7} autoOpen />);

    fireEvent.click(
      await screen.findByRole("checkbox", { name: "Xuất hóa đơn cho công ty" }),
    );
    const confirm = screen.getByRole("button", { name: "Xác nhận phát hành" });
    fireEvent.change(screen.getByLabelText("Tên công ty"), {
      target: { value: "Công ty A" },
    });
    fireEvent.change(screen.getByLabelText("Mã số thuế"), {
      target: { value: "0101234567" },
    });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Địa chỉ công ty"), {
      target: { value: "1 Tràng Tiền, Hà Nội" },
    });
    fireEvent.click(confirm);

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/sales/orders/7/e-invoice", {
        method: "POST",
        body: {
          NguoiMua: {
            TenDonVi: "Công ty A",
            MaSoThue: "0101234567",
            DiaChi: "1 Tràng Tiền, Hà Nội",
          },
        },
      }),
    );
  });

  it("resends the same invoice to a corrected address after a mail failure", async () => {
    const failedMail = {
      ...issued,
      Email: {
        DiaChi: "ke-toan@exmaple.con",
        TrangThai: "Gửi lỗi",
        Loi: "Máy chủ email từ chối địa chỉ người nhận.",
        ThoiDiemGui: null,
        SoLanGui: 1,
      },
    };
    const sentMail = {
      ...issued,
      Email: {
        DiaChi: "ketoan@example.com",
        TrangThai: "Đã gửi",
        Loi: null,
        ThoiDiemGui: "2026-11-29T12:00:00",
        SoLanGui: 2,
      },
    };
    fetchMock.mockResolvedValueOnce(failedMail);
    fetchMock.mockResolvedValueOnce(sentMail);
    render(<EInvoicePanel orderId={7} autoOpen />);

    expect(
      await screen.findByText("Máy chủ email từ chối địa chỉ người nhận."),
    ).toBeInTheDocument();
    // Still issued and printable while the mail failed.
    expect(
      screen.getByRole("button", { name: "In hóa đơn" }),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Gửi PDF tới địa chỉ"), {
      target: { value: "ketoan@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Gửi lại email" }));

    expect(await screen.findByText("Đã gửi")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith("/sales/orders/7/e-invoice/email", {
      method: "POST",
      body: { Email: "ketoan@example.com" },
    });
    expect(
      fetchMock.mock.calls.filter(
        ([path]) => path === "/sales/orders/7/e-invoice",
      ),
    ).toHaveLength(1);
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
      name: "In hóa đơn",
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

  it("mails an invoice issued without email when the guest asks later", async () => {
    fetchMock.mockResolvedValueOnce(issued);
    fetchMock.mockResolvedValueOnce({
      ...issued,
      Email: {
        DiaChi: "khach@example.com",
        TrangThai: "Đã gửi",
        Loi: null,
        ThoiDiemGui: "2026-11-29T12:00:00",
        SoLanGui: 1,
      },
    });
    render(<EInvoicePanel orderId={7} />);

    const send = await screen.findByRole("button", { name: "Gửi qua email" });
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Gửi PDF tới địa chỉ"), {
      target: { value: "khach@example.com" },
    });
    fireEvent.click(send);

    expect(await screen.findByText("Đã gửi")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith("/sales/orders/7/e-invoice/email", {
      method: "POST",
      body: { Email: "khach@example.com" },
    });
  });
});
