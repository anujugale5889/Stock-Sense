const envBase = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim();

export const API_BASE_URL = (envBase || "http://127.0.0.1:8000").replace(/\/+$/, "");
export const API_PREFIX = `${API_BASE_URL}/api`;
