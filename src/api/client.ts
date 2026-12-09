import { demoEngine } from "../demo/demoEngine";
import {
  API_PREFIX,
  CAN_USE_LIVE_API,
  DEFAULT_DEMO_MODE,
  DEMO_MODE_STORAGE_KEY,
} from "./config";
import type {
  ActionType,
  ActivityLogListResponse,
  ApiErrorPayload,
  BatchListResponse,
  DashboardOverviewResponse,
  DraftStatus,
  ExpiryIntelligenceResponse,
  FacilityListResponse,
  ForecastResponse,
  InventoryTransactionListResponse,
  MedicineDetailResponse,
  MedicineListResponse,
  ProcurementDraftListResponse,
  ProcurementDraftOut,
  ProcurementRecommendationsResponse,
  PurchaseOrderListResponse,
  ReceiveStockRequest,
  ReceiveStockResponse,
  RedistributionRecommendationsResponse,
  ReportKind,
  ReportSummaryResponse,
  ReviewBatchResponse,
  RiskTier,
  SettingsInfoResponse,
  SnapshotStatusResponse,
  StockTransferListResponse,
  StockTransferOut,
  StockoutIntelligenceResponse,
  SubmitDraftsResponse,
  SupplierListResponse,
} from "./types";

function readInitialDemoMode(): boolean {
  if (DEFAULT_DEMO_MODE) return true;
  try {
    const saved = localStorage.getItem(DEMO_MODE_STORAGE_KEY);
    if (saved === "true") return true;
    if (saved === "false" && CAN_USE_LIVE_API) return false;
  } catch {
    // Storage unavailable
  }
  return !CAN_USE_LIVE_API;
}

let activeDemoMode = readInitialDemoMode();

export function isDemoMode(): boolean {
  return activeDemoMode;
}

export function setDemoMode(enabled: boolean): boolean {
  const next = enabled || !CAN_USE_LIVE_API;
  activeDemoMode = next;
  try {
    localStorage.setItem(DEMO_MODE_STORAGE_KEY, String(next));
  } catch {
    // Storage unavailable
  }
  return activeDemoMode;
}

export class ApiClientError extends Error {
  status: number;
  code: string;
  detail?: unknown;

  constructor(status: number, code: string, message: string, detail?: unknown) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

function buildQuery(params?: Record<string, string | number | boolean | null | undefined>) {
  if (!params) return "";
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      sp.set(key, String(value));
    }
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

function isApiErrorPayload(value: unknown): value is ApiErrorPayload {
  return (
    typeof value === "object" &&
    value !== null &&
    "code" in value &&
    typeof value.code === "string" &&
    "message" in value &&
    typeof value.message === "string"
  );
}

type JsonShape = Record<string, JsonRule>;
type JsonRule =
  | "string"
  | "number"
  | "boolean"
  | "object"
  | "array"
  | "scalar"
  | "nullableString"
  | "nullableNumber"
  | { object: JsonShape }
  | { arrayOf: JsonRule };

const objectRule = (shape: JsonShape): JsonRule => ({ object: shape });
const arrayRule = (item: JsonRule): JsonRule => ({ arrayOf: item });
const objectArray = arrayRule("object");
const pageShape: JsonShape = {
  total: "number",
  limit: "number",
  offset: "number",
  items: objectArray,
};
const batchItemShape: JsonShape = {
  id: "number",
  facility_id: "string",
  medicine_id: "string",
  batch_number: "string",
  quantity_on_hand: "number",
  quantity_reserved: "number",
  usable_quantity: "number",
  expiry_date: "nullableString",
  received_date: "string",
  status: "string",
};
const medicineSummaryShape: JsonShape = {
  id: "string",
  name: "string",
  category: "string",
  physical_stock: "number",
  usable_stock: "number",
  facility_positions: objectArray,
};
const draftShape: JsonShape = {
  id: "number",
  facility_id: "string",
  medicine_id: "string",
  action_type: "string",
  recommended_units: "number",
  draft_units: "number",
  status: "string",
};
const responseContracts: Record<string, JsonShape> = {
  "/dashboard/overview": {
    snapshot_date: "string",
    reference_date: "string",
    is_populated: "boolean",
    kpis: objectRule({
      total_medicines: "number",
      total_facilities: "number",
      total_physical_units: "number",
      total_usable_units: "number",
      usable_stock_pct: "nullableNumber",
      at_risk_medicines: "nullableNumber",
    }),
    risk_distribution: objectRule({
      critical: "number",
      high: "number",
      medium: "number",
      low: "number",
      unavailable: "number",
    }),
    category_coverage: objectArray,
    alerts: objectArray,
    recent_activity: objectArray,
  },
  "/dashboard/snapshot-status": {
    status: "string",
    snapshot_date: "string",
    latest_daily_date: "nullableString",
    history_days_present: "number",
    facilities_count: "number",
    medicines_count: "number",
    is_populated: "boolean",
  },
  "/facilities": {
    reference_date: "string",
    total: "number",
    items: arrayRule(objectRule({ id: "string", name: "string", usable_stock: "number" })),
  },
  "/medicines": {
    reference_date: "string",
    total: "number",
    items: arrayRule(objectRule(medicineSummaryShape)),
  },
  "/suppliers": {
    total: "number",
    items: arrayRule(
      objectRule({
        id: "string",
        name: "string",
        expected_lead_time_days: "number",
        medicine_count: "number",
      }),
    ),
  },
  "/inventory": {
    reference_date: "string",
    total: "number",
    items: arrayRule(objectRule(medicineSummaryShape)),
  },
  "/inventory/:id": {
    medicine: objectRule(medicineSummaryShape),
    batches: arrayRule(objectRule(batchItemShape)),
  },
  "/inventory/receive": {
    batch: objectRule(batchItemShape),
    transaction: objectRule({
      id: "number",
      facility_id: "string",
      medicine_id: "string",
      batch_id: "number",
      transaction_type: "string",
      quantity: "number",
      created_at: "string",
    }),
  },
  "/inventory/transactions": { ...pageShape },
  "/batches": {
    reference_date: "string",
    total: "number",
    limit: "number",
    offset: "number",
    items: arrayRule(objectRule(batchItemShape)),
  },
  "/forecast": {
    methodology: "string",
    status: "string",
    accuracy_evaluated: "boolean",
    history_days: "number",
    horizon_days: "number",
    eligible_observation_days: "number",
    baseline_daily_rate: "nullableNumber",
    forecast_series: objectArray,
    historical_series: objectArray,
  },
  "/stockouts": {
    reference_date: "string",
    watchlist_total: "number",
    watchlist: objectArray,
    events_total: "number",
    limit: "number",
    offset: "number",
    events: objectArray,
  },
  "/expiry": {
    reference_date: "string",
    total: "number",
    limit: "number",
    offset: "number",
    by_facility: objectArray,
    by_medicine: objectArray,
    items: objectArray,
  },
  "/expiry/batches/:id/review": {
    batch: objectRule(batchItemShape),
    message: "string",
  },
  "/procurement/recommendations": {
    reference_date: "string",
    total: "number",
    items: objectArray,
  },
  "/procurement/drafts": { total: "number", items: arrayRule(objectRule(draftShape)) },
  "/procurement/drafts/submit": {
    submitted_count: "number",
    authorised_by: "string",
    items: arrayRule(objectRule(draftShape)),
  },
  "/procurement/drafts/:id": draftShape,
  "/purchase-orders": { ...pageShape },
  "/redistribution/recommendations": {
    reference_date: "string",
    total: "number",
    items: objectArray,
  },
  "/transfers": { ...pageShape },
  "/transfers/recommend": { id: "number", source_facility_id: "string", target_facility_id: "string" },
  "/transfers/:id/authorise": { id: "number", source_facility_id: "string", target_facility_id: "string" },
  "/transfers/:id/reject": { id: "number", source_facility_id: "string", target_facility_id: "string" },
  "/activity": { ...pageShape },
  "/reports/summary": {
    kind: "string",
    title: "string",
    reference_date: "string",
    columns: arrayRule("string"),
    rows: arrayRule(arrayRule("scalar")),
    row_count: "number",
  },
  "/settings/info": {
    app_name: "string",
    app_version: "string",
    environment: "string",
    read_only_mode: "boolean",
    snapshot_date: "string",
    history_days: "number",
    dataset_name: "string",
    dataset_version: "string",
  },
};

function isJsonRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function matchesJsonRule(value: unknown, rule: JsonRule): boolean {
  if (typeof rule === "object") {
    if ("object" in rule) return matchesJsonShape(value, rule.object);
    return Array.isArray(value) && value.every((item) => matchesJsonRule(item, rule.arrayOf));
  }
  switch (rule) {
    case "string":
      return typeof value === "string";
    case "number":
      return typeof value === "number" && Number.isFinite(value);
    case "boolean":
      return typeof value === "boolean";
    case "object":
      return isJsonRecord(value);
    case "array":
      return Array.isArray(value);
    case "scalar":
      return value === null || typeof value === "string" || (typeof value === "number" && Number.isFinite(value));
    case "nullableString":
      return value === null || typeof value === "string";
    case "nullableNumber":
      return value === null || (typeof value === "number" && Number.isFinite(value));
  }
}

function matchesJsonShape(value: unknown, shape: JsonShape): boolean {
  if (!isJsonRecord(value)) return false;
  return Object.entries(shape).every(
    ([key, rule]) => key in value && matchesJsonRule(value[key], rule),
  );
}

function responseContractFor(path: string): JsonShape | undefined {
  const exactMatch = responseContracts[path];
  if (exactMatch) return exactMatch;
  if (/^\/inventory\/[^/]+$/.test(path)) return responseContracts["/inventory/:id"];
  if (/^\/expiry\/batches\/[^/]+\/review$/.test(path)) {
    return responseContracts["/expiry/batches/:id/review"];
  }
  if (/^\/procurement\/drafts\/\d+$/.test(path)) {
    return responseContracts["/procurement/drafts/:id"];
  }
  if (/^\/transfers\/\d+\/authorise$/.test(path)) {
    return responseContracts["/transfers/:id/authorise"];
  }
  if (/^\/transfers\/\d+\/reject$/.test(path)) {
    return responseContracts["/transfers/:id/reject"];
  }
  return responseContracts[path];
}

async function runDemo<T>(compute: () => T, signal?: AbortSignal): Promise<T> {
  if (signal?.aborted) {
    throw new DOMException("Aborted", "AbortError");
  }
  return compute();
}

async function requestJson<T>(
  path: string,
  options: RequestInit & { params?: Record<string, string | number | boolean | null | undefined> } = {},
): Promise<T> {
  if (!API_PREFIX) {
    throw new ApiClientError(
      0,
      "api_not_configured",
      "Backend API URL is not configured (VITE_API_BASE_URL). Switch to Demo Mode to inspect simulated supply data.",
    );
  }
  const { params, headers, ...rest } = options;
  const url = `${API_PREFIX}${path}${buildQuery(params)}`;

  const controller = new AbortController();
  const abortFromCaller = () => controller.abort();
  if (options.signal?.aborted) {
    throw new DOMException("Aborted", "AbortError");
  }
  options.signal?.addEventListener("abort", abortFromCaller, { once: true });
  const timeout = window.setTimeout(() => controller.abort(), 15_000);
  try {
    const res = await fetch(url, {
      ...rest,
      signal: controller.signal,
      headers: {
        ...(rest.body ? { "Content-Type": "application/json" } : {}),
        ...(headers || {}),
      },
    });
    const contentType = res.headers.get("content-type") ?? "";
    let parsed: unknown = null;
    if (contentType.includes("application/json")) {
      try {
        parsed = await res.json();
      } catch {
        if (res.ok) {
          throw new ApiClientError(
            res.status,
            "invalid_response",
            "The API returned an unreadable JSON response. No data was displayed.",
          );
        }
      }
    } else {
      parsed = await res.text();
    }

    if (!res.ok) {
      if (isApiErrorPayload(parsed)) {
        throw new ApiClientError(res.status, parsed.code, parsed.message, parsed.detail);
      }
      if (parsed && typeof parsed === "object" && "detail" in parsed) {
        throw new ApiClientError(
          res.status,
          `http_${res.status}`,
          typeof (parsed as { detail: unknown }).detail === "string"
            ? (parsed as { detail: string }).detail
            : `Request failed with HTTP ${res.status}.`,
          (parsed as { detail: unknown }).detail,
        );
      }
      throw new ApiClientError(
        res.status,
        `http_${res.status}`,
        `Request failed with HTTP ${res.status}.`,
      );
    }

    if (!contentType.includes("application/json") || parsed === null) {
      throw new ApiClientError(
        res.status,
        "invalid_response",
        "The API response did not contain usable JSON data. No data was displayed.",
      );
    }

    const responseContract = responseContractFor(path);
    if (!responseContract) {
      throw new ApiClientError(
        res.status,
        "response_contract_missing",
        "This API endpoint has no response validator. No data was displayed.",
      );
    }
    if (!matchesJsonShape(parsed, responseContract)) {
      throw new ApiClientError(
        res.status,
        "invalid_response",
        "The API response did not match the expected data format. No data was displayed.",
      );
    }

    return parsed as T;
  } catch (err) {
    if (err instanceof ApiClientError || options.signal?.aborted) {
      throw err;
    }
    if (controller.signal.aborted) {
      throw new ApiClientError(0, "request_timeout", "The API request timed out. Retry or switch to Demo Mode.");
    }
    throw new ApiClientError(
      0,
      "network_error",
      "Unable to reach Stock Sense API. Verify the backend is running or switch to Demo Mode.",
    );
  } finally {
    window.clearTimeout(timeout);
    options.signal?.removeEventListener("abort", abortFromCaller);
  }
}

async function requestReportCsv(kind: ReportKind): Promise<Blob> {
  if (!API_PREFIX) {
    throw new ApiClientError(
      0,
      "api_not_configured",
      "Backend API URL is not configured. Switch to Demo Mode to export simulated data.",
    );
  }
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 15_000);
  try {
    const response = await fetch(
      `${API_PREFIX}/reports/export${buildQuery({ kind })}`,
      { signal: controller.signal },
    );
    if (!response.ok) {
      let payload: unknown = null;
      try {
        payload = await response.json();
      } catch {
        payload = null;
      }
      if (isApiErrorPayload(payload)) {
        throw new ApiClientError(response.status, payload.code, payload.message, payload.detail);
      }
      throw new ApiClientError(
        response.status,
        `http_${response.status}`,
        `CSV export failed with HTTP ${response.status}.`,
      );
    }
    if (!response.headers.get("content-type")?.toLowerCase().includes("text/csv")) {
      throw new ApiClientError(
        response.status,
        "invalid_response",
        "The API did not return a CSV file. No download was started.",
      );
    }
    return await response.blob();
  } catch (error) {
    if (error instanceof ApiClientError) throw error;
    if (controller.signal.aborted) {
      throw new ApiClientError(0, "request_timeout", "The CSV export timed out. Retry or switch to Demo Mode.");
    }
    throw new ApiClientError(
      0,
      "network_error",
      "Unable to reach Stock Sense API. Verify the backend is running or switch to Demo Mode.",
    );
  } finally {
    window.clearTimeout(timeout);
  }
}

export const api = {
  getOverview: (signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getOverview(), signal)
      : requestJson<DashboardOverviewResponse>("/dashboard/overview", { signal }),

  getSnapshotStatus: (signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getSnapshotStatus(), signal)
      : requestJson<SnapshotStatusResponse>("/dashboard/snapshot-status", { signal }),

  getFacilities: (signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getFacilities(), signal)
      : requestJson<FacilityListResponse>("/facilities", { signal }),

  getMedicines: (signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getMedicines(), signal)
      : requestJson<MedicineListResponse>("/medicines", { signal }),

  getSuppliers: (signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getSuppliers(), signal)
      : requestJson<SupplierListResponse>("/suppliers", { signal }),

  getInventory: (
    params?: {
      facility_id?: string | null;
      category?: string | null;
      risk_tier?: RiskTier | null;
      low_stock_only?: boolean;
      search?: string | null;
    },
    signal?: AbortSignal,
  ) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getMedicines(params), signal)
      : requestJson<MedicineListResponse>("/inventory", { params, signal }),

  getMedicineDetail: (medicineId: string, signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getMedicineDetail(medicineId), signal)
      : requestJson<MedicineDetailResponse>(`/inventory/${encodeURIComponent(medicineId)}`, { signal }),

  getBatches: (
    params?: {
      facility_id?: string | null;
      medicine_id?: string | null;
      status?: string | null;
      include_depleted?: boolean;
      search?: string | null;
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal,
  ) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getBatches(params), signal)
      : requestJson<BatchListResponse>("/batches", { params, signal }),

  getInventoryTransactions: (
    params?: { facility_id?: string | null; medicine_id?: string | null; limit?: number; offset?: number },
    signal?: AbortSignal,
  ) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getInventoryTransactions(params), signal)
      : requestJson<InventoryTransactionListResponse>("/inventory/transactions", { params, signal }),

  receiveStock: (payload: ReceiveStockRequest) =>
    isDemoMode()
      ? runDemo(() => demoEngine.receiveStock(payload))
      : requestJson<ReceiveStockResponse>("/inventory/receive", {
          method: "POST",
          body: JSON.stringify(payload),
        }),

  getForecast: (
    params: {
      medicine_id?: string | null;
      facility_id?: string | null;
      history_days?: number;
      horizon_days?: number;
    },
    signal?: AbortSignal,
  ) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getForecast(params), signal)
      : requestJson<ForecastResponse>("/forecast", { params, signal }),

  getStockouts: (
    params?: {
      facility_id?: string | null;
      medicine_id?: string | null;
      cause?: string | null;
      risk_tier?: RiskTier | null;
      open_only?: boolean;
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal,
  ) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getStockouts(params), signal)
      : requestJson<StockoutIntelligenceResponse>("/stockouts", { params, signal }),

  getExpiry: (
    params?: {
      window_days?: number | null;
      facility_id?: string | null;
      medicine_id?: string | null;
      include_quarantined?: boolean;
      include_expired?: boolean;
      reviewed?: boolean | null;
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal,
  ) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getExpiry(params), signal)
      : requestJson<ExpiryIntelligenceResponse>("/expiry", { params, signal }),

  reviewExpiryBatch: (batchId: number, payload: { reviewed_by: string; notes?: string }) =>
    isDemoMode()
      ? runDemo(() => demoEngine.reviewExpiryBatch(batchId, payload))
      : requestJson<ReviewBatchResponse>(`/expiry/batches/${batchId}/review`, {
          method: "POST",
          body: JSON.stringify(payload),
        }),

  getProcurementRecommendations: (signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getProcurementRecommendations(), signal)
      : requestJson<ProcurementRecommendationsResponse>("/procurement/recommendations", { signal }),

  getProcurementDrafts: (status?: DraftStatus | null, signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getProcurementDrafts(status), signal)
      : requestJson<ProcurementDraftListResponse>("/procurement/drafts", {
          params: status ? { status } : undefined,
          signal,
        }),

  createProcurementDraft: (payload: {
    facility_id: string;
    medicine_id: string;
    draft_units?: number;
    action_type?: ActionType;
    source_facility_id?: string | null;
  }) =>
    isDemoMode()
      ? runDemo(() => demoEngine.createProcurementDraft(payload))
      : requestJson<ProcurementDraftOut>("/procurement/drafts", {
          method: "POST",
          body: JSON.stringify(payload),
        }),

  updateProcurementDraft: (draftId: number, draftUnits: number) =>
    isDemoMode()
      ? runDemo(() => demoEngine.updateProcurementDraft(draftId, draftUnits))
      : requestJson<ProcurementDraftOut>(`/procurement/drafts/${draftId}`, {
          method: "PATCH",
          body: JSON.stringify({ draft_units: draftUnits }),
        }),

  discardProcurementDraft: (draftId: number) =>
    isDemoMode()
      ? runDemo(() => demoEngine.discardProcurementDraft(draftId))
      : requestJson<ProcurementDraftOut>(`/procurement/drafts/${draftId}`, {
          method: "DELETE",
        }),

  submitProcurementDrafts: (payload: {
    draft_ids: number[];
    authorised_by: string;
    confirm_submit: true;
  }) =>
    isDemoMode()
      ? runDemo(() => demoEngine.submitProcurementDrafts(payload))
      : requestJson<SubmitDraftsResponse>("/procurement/drafts/submit", {
          method: "POST",
          body: JSON.stringify(payload),
        }),

  getPurchaseOrders: (
    params?: { facility_id?: string | null; medicine_id?: string | null; status?: string | null; limit?: number },
    signal?: AbortSignal,
  ) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getPurchaseOrders(params), signal)
      : requestJson<PurchaseOrderListResponse>("/purchase-orders", { params, signal }),

  getRedistributionRecommendations: (signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getRedistributionRecommendations(), signal)
      : requestJson<RedistributionRecommendationsResponse>("/redistribution/recommendations", { signal }),

  getTransfers: (
    params?: {
      status?: string | null;
      source_facility_id?: string | null;
      target_facility_id?: string | null;
      medicine_id?: string | null;
      limit?: number;
    },
    signal?: AbortSignal,
  ) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getTransfers(params), signal)
      : requestJson<StockTransferListResponse>("/transfers", { params, signal }),

  createRecommendedTransfer: (payload: {
    source_facility_id: string;
    target_facility_id: string;
    medicine_id: string;
    quantity: number;
    requested_by: string;
  }) =>
    isDemoMode()
      ? runDemo(() => demoEngine.createRecommendedTransfer(payload))
      : requestJson<StockTransferOut>("/transfers/recommend", {
          method: "POST",
          body: JSON.stringify(payload),
        }),

  authoriseTransfer: (transferId: number, payload: { authorised_by: string; confirm: true; notes?: string }) =>
    isDemoMode()
      ? runDemo(() => demoEngine.authoriseTransfer(transferId, payload))
      : requestJson<StockTransferOut>(`/transfers/${transferId}/authorise`, {
          method: "POST",
          body: JSON.stringify(payload),
        }),

  rejectTransfer: (transferId: number, payload: { authorised_by: string; confirm: true; notes?: string }) =>
    isDemoMode()
      ? runDemo(() => demoEngine.rejectTransfer(transferId, payload))
      : requestJson<StockTransferOut>(`/transfers/${transferId}/reject`, {
          method: "POST",
          body: JSON.stringify(payload),
        }),

  getActivityLogs: (params?: { limit?: number; offset?: number }, signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getActivityLogs(params), signal)
      : requestJson<ActivityLogListResponse>("/activity", { params, signal }),

  getReportSummary: (kind: ReportKind, signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getReportSummary(kind), signal)
      : requestJson<ReportSummaryResponse>("/reports/summary", { params: { kind }, signal }),

  exportReportCsvUrl: (kind: ReportKind) =>
    API_PREFIX ? `${API_PREFIX}/reports/export${buildQuery({ kind })}` : `#demo-export-${kind}`,

  downloadReportCsv: async (kind: ReportKind, filename: string): Promise<void> => {
    if (isDemoMode()) {
      const csv = demoEngine.buildCsvContent(kind);
      const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      return;
    }
    const blob = await requestReportCsv(kind);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  },

  getSettingsInfo: (signal?: AbortSignal) =>
    isDemoMode()
      ? runDemo(() => demoEngine.getSettingsInfo(), signal)
      : requestJson<SettingsInfoResponse>("/settings/info", { signal }),
};
