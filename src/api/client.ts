import { API_PREFIX } from "./config";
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

async function requestJson<T>(
  path: string,
  options: RequestInit & { params?: Record<string, string | number | boolean | null | undefined> } = {},
): Promise<T> {
  const { params, headers, ...rest } = options;
  const url = `${API_PREFIX}${path}${buildQuery(params)}`;

  let res: Response;
  try {
    res = await fetch(url, {
      ...rest,
      headers: {
        ...(rest.body ? { "Content-Type": "application/json" } : {}),
        ...(headers || {}),
      },
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiClientError(
      0,
      "network_error",
      "Unable to reach Stock Sense API. Verify the local backend is running on http://127.0.0.1:8000.",
    );
  }

  const contentType = res.headers.get("content-type") ?? "";
  let parsed: unknown = null;
  if (contentType.includes("application/json")) {
    try {
      parsed = await res.json();
    } catch {
      parsed = null;
    }
  } else {
    parsed = await res.text();
  }

  if (!res.ok) {
    if (parsed && typeof parsed === "object" && "code" in parsed && "message" in parsed) {
      const errObj = parsed as ApiErrorPayload;
      throw new ApiClientError(res.status, errObj.code, errObj.message, errObj.detail);
    }
    if (parsed && typeof parsed === "object" && "detail" in parsed) {
      throw new ApiClientError(
        res.status,
        `http_${res.status}`,
        typeof (parsed as { detail: unknown }).detail === "string"
          ? ((parsed as { detail: string }).detail)
          : `Request failed with HTTP ${res.status}.`,
        (parsed as { detail: unknown }).detail,
      );
    }
    throw new ApiClientError(res.status, `http_${res.status}`, `Request failed with HTTP ${res.status}.`);
  }

  return parsed as T;
}

export const api = {
  getOverview: (signal?: AbortSignal) =>
    requestJson<DashboardOverviewResponse>("/dashboard/overview", { signal }),

  getSnapshotStatus: (signal?: AbortSignal) =>
    requestJson<SnapshotStatusResponse>("/dashboard/snapshot-status", { signal }),

  getFacilities: (signal?: AbortSignal) =>
    requestJson<FacilityListResponse>("/facilities", { signal }),

  getMedicines: (signal?: AbortSignal) =>
    requestJson<MedicineListResponse>("/medicines", { signal }),

  getSuppliers: (signal?: AbortSignal) =>
    requestJson<SupplierListResponse>("/suppliers", { signal }),

  getInventory: (
    params?: {
      facility_id?: string | null;
      category?: string | null;
      risk_tier?: RiskTier | null;
      low_stock_only?: boolean;
      search?: string | null;
    },
    signal?: AbortSignal,
  ) => requestJson<MedicineListResponse>("/inventory", { params, signal }),

  getMedicineDetail: (medicineId: string, signal?: AbortSignal) =>
    requestJson<MedicineDetailResponse>(`/inventory/${encodeURIComponent(medicineId)}`, { signal }),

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
  ) => requestJson<BatchListResponse>("/batches", { params, signal }),

  getInventoryTransactions: (
    params?: { facility_id?: string | null; medicine_id?: string | null; limit?: number; offset?: number },
    signal?: AbortSignal,
  ) => requestJson<InventoryTransactionListResponse>("/inventory/transactions", { params, signal }),

  receiveStock: (payload: ReceiveStockRequest) =>
    requestJson<ReceiveStockResponse>("/inventory/receive", {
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
  ) => requestJson<ForecastResponse>("/forecast", { params, signal }),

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
  ) => requestJson<StockoutIntelligenceResponse>("/stockouts", { params, signal }),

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
  ) => requestJson<ExpiryIntelligenceResponse>("/expiry", { params, signal }),

  reviewExpiryBatch: (batchId: number, payload: { reviewed_by: string; notes?: string }) =>
    requestJson<ReviewBatchResponse>(`/expiry/batches/${batchId}/review`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getProcurementRecommendations: (signal?: AbortSignal) =>
    requestJson<ProcurementRecommendationsResponse>("/procurement/recommendations", { signal }),

  getProcurementDrafts: (status?: DraftStatus | null, signal?: AbortSignal) =>
    requestJson<ProcurementDraftListResponse>("/procurement/drafts", {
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
    requestJson<ProcurementDraftOut>("/procurement/drafts", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateProcurementDraft: (draftId: number, draftUnits: number) =>
    requestJson<ProcurementDraftOut>(`/procurement/drafts/${draftId}`, {
      method: "PATCH",
      body: JSON.stringify({ draft_units: draftUnits }),
    }),

  discardProcurementDraft: (draftId: number) =>
    requestJson<ProcurementDraftOut>(`/procurement/drafts/${draftId}`, {
      method: "DELETE",
    }),

  submitProcurementDrafts: (payload: {
    draft_ids: number[];
    authorised_by: string;
    confirm_submit: true;
  }) =>
    requestJson<SubmitDraftsResponse>("/procurement/drafts/submit", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getPurchaseOrders: (
    params?: { facility_id?: string | null; medicine_id?: string | null; status?: string | null; limit?: number },
    signal?: AbortSignal,
  ) => requestJson<PurchaseOrderListResponse>("/purchase-orders", { params, signal }),

  getRedistributionRecommendations: (signal?: AbortSignal) =>
    requestJson<RedistributionRecommendationsResponse>("/redistribution/recommendations", { signal }),

  getTransfers: (
    params?: {
      status?: string | null;
      source_facility_id?: string | null;
      target_facility_id?: string | null;
      medicine_id?: string | null;
      limit?: number;
    },
    signal?: AbortSignal,
  ) => requestJson<StockTransferListResponse>("/transfers", { params, signal }),

  createRecommendedTransfer: (payload: {
    source_facility_id: string;
    target_facility_id: string;
    medicine_id: string;
    quantity: number;
    requested_by: string;
  }) =>
    requestJson<StockTransferOut>("/transfers/recommend", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  authoriseTransfer: (transferId: number, payload: { authorised_by: string; confirm: true; notes?: string }) =>
    requestJson<StockTransferOut>(`/transfers/${transferId}/authorise`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  rejectTransfer: (transferId: number, payload: { authorised_by: string; confirm: true; notes?: string }) =>
    requestJson<StockTransferOut>(`/transfers/${transferId}/reject`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getActivityLogs: (params?: { limit?: number; offset?: number }, signal?: AbortSignal) =>
    requestJson<ActivityLogListResponse>("/activity", { params, signal }),

  getReportSummary: (kind: ReportKind, signal?: AbortSignal) =>
    requestJson<ReportSummaryResponse>("/reports/summary", { params: { kind }, signal }),

  exportReportCsvUrl: (kind: ReportKind) =>
    `${API_PREFIX}/reports/export${buildQuery({ kind })}`,

  getSettingsInfo: (signal?: AbortSignal) =>
    requestJson<SettingsInfoResponse>("/settings/info", { signal }),
};
