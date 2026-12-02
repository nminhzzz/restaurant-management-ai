import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/api-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api-client")>();
  return { ...actual, apiFetch: vi.fn() };
});
import { apiFetch } from "@/lib/api-client";

import { RevenueChart } from "./revenue-chart";
import { revenueResponse, stubFetch } from "./test-helpers";

describe("RevenueChart", () => {
  it("renders both a table and a chart", async () => {
    stubFetch(revenueResponse);

    render(<RevenueChart />);

    expect(await screen.findByRole("table")).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: /biểu đồ doanh thu/i }),
    ).toBeInTheDocument();
  });

  it("ranks the best sellers over the same period as the revenue shown", async () => {
    stubFetch(revenueResponse);

    render(<RevenueChart />);

    // The best-seller table mounts only once the revenue has loaded, so its request
    // follows a render later; wait for it instead of reading the calls right away.
    const reportPaths = () =>
      (apiFetch as unknown as ReturnType<typeof vi.fn>).mock.calls
        .map(([path]) => String(path))
        .filter((path) => path.startsWith("/reports/"));
    await waitFor(() =>
      expect(
        reportPaths().some((path) => path.startsWith("/reports/dishes")),
      ).toBe(true),
    );
    const paths = reportPaths();
    const revenue = paths.find((path) => path.startsWith("/reports/revenue"));
    const dishes = paths.find((path) => path.startsWith("/reports/dishes"));
    const anchor = /anchor=(\d{4}-\d{2}-\d{2})/.exec(revenue ?? "")?.[1];
    // TC-REP-09: without the anchor the API fell back to the current period.
    expect(anchor).toBeDefined();
    expect(dishes).toContain(`anchor=${anchor}`);
  });

  // Revenue never includes QR money awaiting confirmation, so that amount is not shown at all.
  it("shows revenue without the amount still awaiting payment confirmation", async () => {
    stubFetch({ ...revenueResponse, provisional: "345678" });

    render(<RevenueChart />);

    expect(await screen.findByText("1.000.000 ₫")).toBeInTheDocument();
    expect(
      screen.queryByText(/tạm tính|đối soát|Chưa chốt/),
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/345\.678/)).not.toBeInTheDocument();
  });

  // FR-REP-01: revenue must also break down by order type, not only by date/table/method.
  it("breaks revenue down by order type", async () => {
    stubFetch({
      ...revenueResponse,
      items: [
        { key: "Tại chỗ", DoanhThu: "700000", SoDon: 2 },
        { key: "Mang về", DoanhThu: "300000", SoDon: 1 },
      ],
    });

    render(<RevenueChart />);

    fireEvent.click(await screen.findByRole("button", { name: "Loại đơn" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(
        expect.stringContaining("group_by=order_type"),
      ),
    );
    expect((await screen.findAllByText("Tại chỗ")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Mang về").length).toBeGreaterThan(0);
  });

  it("shows the empty state with a hint when the period has no data", async () => {
    stubFetch({ total: "0", items: [], provisional: "0" });

    render(<RevenueChart />);

    expect(
      await screen.findByText(/Chưa có dữ liệu trong kỳ/),
    ).toBeInTheDocument();
  });
});
