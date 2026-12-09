import type { IconName } from "./Icon";

export const navigation = [
  { id: "overview", label: "Overview", icon: "grid" },
  { id: "inventory", label: "Inventory", icon: "box" },
  { id: "forecast", label: "Demand Forecast", icon: "trend" },
  { id: "stockout", label: "Stockout Intelligence", icon: "alert" },
  { id: "expiry", label: "Expiry Intelligence", icon: "clock" },
  { id: "procurement", label: "Procurement Planner", icon: "cart" },
  { id: "reports", label: "Reports", icon: "report" },
  { id: "settings", label: "Settings", icon: "settings" },
] as const satisfies readonly { id: string; label: string; icon: IconName }[];

export type Page = (typeof navigation)[number]["id"];

export const themes = [
  { id: "emerald-dark", label: "Emerald Dark" },
  { id: "emerald-light", label: "Emerald Light" },
  { id: "ice-dark", label: "Ice Blue Dark" },
  { id: "ice-light", label: "Ice Blue Light" },
] as const;

export type Theme = (typeof themes)[number]["id"];
export const risks = ["Critical", "High", "Medium", "Low"] as const;
export type Risk = (typeof risks)[number];

export const snapshot = new Date("2026-06-26T12:00:00Z");

export const DISPLAY_NAME_STORAGE_KEY = "stock-sense-display-name";
export const MAX_DISPLAY_NAME_LENGTH = 50;

export function normalizeDisplayName(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const cleaned = raw.trim().replace(/\s+/g, " ");
  if (!cleaned) return null;
  return cleaned.slice(0, MAX_DISPLAY_NAME_LENGTH);
}

export function loadSavedDisplayName(): string | null {
  try {
    return normalizeDisplayName(localStorage.getItem(DISPLAY_NAME_STORAGE_KEY));
  } catch {
    return null;
  }
}

export function saveDisplayName(raw: string): string | null {
  const normalized = normalizeDisplayName(raw);
  if (!normalized) return null;
  try {
    localStorage.setItem(DISPLAY_NAME_STORAGE_KEY, normalized);
  } catch {
    // Ignore storage unavailability while preserving in-memory session state
  }
  return normalized;
}

export function getInitials(name: string | null): string {
  const normalized = normalizeDisplayName(name);
  if (!normalized) return "OP";
  const parts = normalized.split(" ").filter(Boolean);
  if (parts.length === 1) {
    return parts[0].slice(0, 2).toUpperCase();
  }
  return `${parts[0][0] ?? ""}${parts[parts.length - 1][0] ?? ""}`.toUpperCase();
}

export function getTimeGreeting(now: Date = new Date()): string {
  const hour = now.getHours();
  if (hour >= 5 && hour < 12) return "Good morning";
  if (hour >= 12 && hour < 17) return "Good afternoon";
  return "Good evening";
}

export const formatNumber = (value: number) => value.toLocaleString("en-US");

export const formatDate = (date: string | Date) =>
  new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" }).format(
    new Date(date),
  );

export const formatDateTime = (iso: string) =>
  new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(iso));

export const daysFromSnapshot = (date: string, refDate?: string) => {
  const base = refDate ? new Date(`${refDate}T12:00:00Z`).getTime() : snapshot.getTime();
  return Math.ceil((new Date(`${date.slice(0, 10)}T12:00:00Z`).getTime() - base) / 86_400_000);
};
