const rawApiBase = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ?? "";
const rawDemoFlag = (import.meta.env.VITE_DEMO_MODE as string | undefined)?.trim().toLowerCase() ?? "";

export const HAS_CONFIGURED_API_BASE = Boolean(rawApiBase);
export const EXPLICIT_DEMO_ENV = rawDemoFlag === "true";
export const DEMO_MODE_STORAGE_KEY = "stock-sense-demo-mode";

export const API_BASE_URL = rawApiBase.replace(/\/+$/, "");
export const API_PREFIX = API_BASE_URL
  ? API_BASE_URL.endsWith("/api")
    ? API_BASE_URL
    : `${API_BASE_URL}/api`
  : "";
export const CAN_USE_LIVE_API = Boolean(API_PREFIX);
export const DEFAULT_DEMO_MODE =
  EXPLICIT_DEMO_ENV || !HAS_CONFIGURED_API_BASE;
