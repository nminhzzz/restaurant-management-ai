import {
  BookOpen,
  ChartColumn,
  ChefHat,
  ClipboardList,
  MessageSquareText,
  Package,
  ReceiptText,
  Settings,
  type LucideIcon,
} from "lucide-react";

export type ModuleKey =
  | "catalog"
  | "sales"
  | "orders"
  | "kitchen"
  | "inventory"
  | "reports"
  | "settings"
  | "assistant";

export interface ModuleDescriptor {
  key: ModuleKey;
  path: string;
  title: string;
  icon: LucideIcon;
  allowedRoles: string[]; // UI only; API still enforces NFR-04
}

export const MODULE_LIST: readonly ModuleDescriptor[] = [
  {
    key: "catalog",
    path: "/catalog",
    title: "Danh mục",
    icon: BookOpen,
    // Cashier reads dishes and table status (report §4.4.2, Bảng 12).
    allowedRoles: ["MANAGER", "CASHIER", "WAREHOUSE"],
  },
  {
    key: "sales",
    path: "/sales",
    title: "Bán hàng",
    icon: ReceiptText,
    allowedRoles: ["MANAGER", "CASHIER"],
  },
  {
    // A Sales screen with its own navigation entry for the Manager (FR-SALE-25).
    key: "orders",
    path: "/orders",
    title: "Quản lý đơn hàng",
    icon: ClipboardList,
    allowedRoles: ["MANAGER"],
  },
  {
    // Handoff 2026-11-29: the kitchen (WAREHOUSE role) works sent dishes off here.
    key: "kitchen",
    path: "/kitchen",
    title: "Bếp",
    icon: ChefHat,
    allowedRoles: ["MANAGER", "WAREHOUSE"],
  },
  {
    key: "inventory",
    path: "/inventory",
    title: "Kho",
    icon: Package,
    allowedRoles: ["MANAGER", "WAREHOUSE"],
  },
  {
    key: "reports",
    path: "/reports",
    title: "Báo cáo",
    icon: ChartColumn,
    allowedRoles: ["MANAGER"],
  },
  {
    key: "settings",
    path: "/settings",
    title: "Cài đặt",
    icon: Settings,
    allowedRoles: ["MANAGER"],
  },
  {
    key: "assistant",
    path: "/assistant",
    title: "Trợ lý AI",
    icon: MessageSquareText,
    allowedRoles: ["MANAGER", "CASHIER", "WAREHOUSE"],
  },
];

export const MODULES = Object.fromEntries(
  MODULE_LIST.map((descriptor) => [descriptor.key, descriptor]),
) as Record<ModuleKey, ModuleDescriptor>;

// Each role lands on the screen it opens most, not on the first module in the list.
const HOME_BY_ROLE: Record<string, ModuleKey> = {
  MANAGER: "reports",
  CASHIER: "sales",
  WAREHOUSE: "inventory",
};

export function homePathFor(role: string | null | undefined): string {
  const key = role ? HOME_BY_ROLE[role] : undefined;
  return key ? MODULES[key].path : "/login";
}
