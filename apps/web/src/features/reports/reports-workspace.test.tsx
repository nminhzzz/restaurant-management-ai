import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

vi.mock("@/lib/api-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api-client")>();
  return { ...actual, apiFetch: vi.fn(() => new Promise(() => {})) };
});
import { ReportsWorkspace } from "./reports-workspace";

it("shows only the five report tabs, without cancelled orders or payments", () => {
  render(<ReportsWorkspace />);

  expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
    "Doanh thu",
    "Món ăn",
    "Khung giờ",
    "Lợi nhuận",
    "So sánh",
  ]);
});
