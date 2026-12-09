export type RiskTier = "Critical" | "High" | "Medium" | "Low";
export type FacilityType = "district_depot" | "phc";
export type ActionType = "purchase" | "redistribution";
export type DraftStatus = "draft" | "submitted" | "discarded";
export type ForecastStatus = "baseline_ready" | "insufficient_evidence" | "stale_or_insufficient_data";
export type ExpiryCohort =
  | "expired"
  | "expiring_30d"
  | "expiring_60d"
  | "expiring_90d"
  | "healthy"
  | "quarantined"
  | "missing_expiry";
export type ReportKind =
  | "inventory_snapshot"
  | "demand_summary"
  | "stockout_summary"
  | "expiry_summary"
  | "procurement_draft"
  | "redistribution_summary"
  | "activity_log";

export interface ApiErrorPayload {
  code: string;
  message: string;
  detail?: unknown;
}

export interface SnapshotStatusResponse {
  status: "ready" | "empty";
  snapshot_date: string;
  latest_daily_date: string | null;
  earliest_daily_date: string | null;
  history_days_present: number;
  facilities_count: number;
  suppliers_count: number;
  medicines_count: number;
  active_batches_count: number;
  open_stockout_events_count: number;
  is_populated: boolean;
}

export interface OverviewKpis {
  total_medicines: number;
  total_categories: number;
  total_facilities: number;
  total_physical_units: number;
  total_usable_units: number;
  total_reserved_units: number;
  total_quarantined_units: number;
  usable_stock_pct: number | null;
  at_risk_medicines: number | null;
  critical_medicines: number | null;
  near_expiry_batches: number;
  quarantined_batches: number;
  open_stockout_events: number;
  open_purchase_orders: number;
  in_transit_transfers: number;
}

export interface RiskDistribution {
  critical: number;
  high: number;
  medium: number;
  low: number;
  unavailable: number;
}

export interface CategoryCoverageItem {
  category: string;
  medicine_count: number;
  usable_units: number;
  physical_units: number;
  target_stock_units: number | null;
  coverage_vs_target_pct: number | null;
}

export type AlertKind = "open_stockout" | "near_expiry" | "quarantined_batch" | "delayed_purchase_order";

export interface DashboardAlertItem {
  id: string;
  kind: AlertKind;
  severity: RiskTier;
  title: string;
  detail: string;
  facility_id: string | null;
  medicine_id: string | null;
  event_date: string;
}

export interface RecentActivityItem {
  id: number;
  event_type: string;
  title: string;
  detail: string;
  facility_id: string | null;
  medicine_id: string | null;
  created_at: string;
}

export interface DashboardOverviewResponse {
  snapshot_date: string;
  reference_date: string;
  is_populated: boolean;
  kpis: OverviewKpis;
  risk_distribution: RiskDistribution;
  category_coverage: CategoryCoverageItem[];
  alerts: DashboardAlertItem[];
  recent_activity: RecentActivityItem[];
}

export interface FacilityStockSummary {
  id: string;
  code: string;
  name: string;
  facility_type: FacilityType;
  parent_facility_id: string | null;
  region: string;
  is_active: boolean;
  physical_stock: number;
  usable_stock: number;
  reserved_stock: number;
  quarantined_stock: number;
  active_batch_count: number;
  open_stockout_count: number;
  created_at: string;
}

export interface FacilityListResponse {
  reference_date: string;
  total: number;
  items: FacilityStockSummary[];
}

export interface SupplierSummary {
  id: string;
  code: string;
  name: string;
  region: string;
  expected_lead_time_days: number;
  lead_time_std_days: number;
  is_active: boolean;
  medicine_count: number;
  created_at: string;
}

export interface SupplierListResponse {
  total: number;
  items: SupplierSummary[];
}

export interface FacilityMedicinePosition {
  facility_id: string;
  facility_code: string;
  facility_name: string;
  facility_type: FacilityType;
  physical_stock: number;
  usable_stock: number;
  reserved_stock: number;
  quarantined_stock: number;
  trailing_daily_use: number | null;
  uncensored_days: number;
  coverage_days: number | null;
  has_open_stockout: boolean;
}

export interface MedicineNetworkSummary {
  id: string;
  name: string;
  category: string;
  unit: string;
  preferred_supplier_id: string;
  preferred_supplier_name: string;
  safety_buffer_days: number;
  target_coverage_days: number;
  expiry_alert_days: number;
  is_essential: boolean;
  reference_date: string;
  physical_stock: number;
  usable_stock: number;
  reserved_stock: number;
  quarantined_stock: number;
  active_batch_count: number;
  quarantined_batch_count: number;
  earliest_expiry_batch: string | null;
  earliest_expiry_date: string | null;
  trailing_daily_use: number | null;
  coverage_days: number | null;
  target_stock_units: number | null;
  risk_tier: RiskTier | null;
  open_stockout_count: number;
  facility_positions: FacilityMedicinePosition[];
}

export interface MedicineListResponse {
  reference_date: string;
  total: number;
  items: MedicineNetworkSummary[];
}

export interface BatchItem {
  id: number;
  facility_id: string;
  facility_code: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  batch_number: string;
  quantity_on_hand: number;
  quantity_reserved: number;
  usable_quantity: number;
  expiry_date: string | null;
  received_date: string;
  days_until_expiry: number | null;
  status: string;
  quarantined_at: string | null;
  reviewed_at: string | null;
}

export interface BatchListResponse {
  reference_date: string;
  total: number;
  limit: number;
  offset: number;
  items: BatchItem[];
}

export interface MedicineDetailResponse {
  medicine: MedicineNetworkSummary;
  batches: BatchItem[];
}

export interface ReceiveStockRequest {
  batch_id?: number | null;
  facility_id?: string | null;
  medicine_id?: string | null;
  batch_number?: string | null;
  expiry_date?: string | null;
  units: number;
  received_date?: string | null;
  reference_code?: string | null;
  notes?: string | null;
  recorded_by?: string;
}

export interface InventoryTransactionItem {
  id: number;
  facility_id: string;
  medicine_id: string;
  batch_id: number;
  batch_number: string;
  transaction_type: string;
  quantity: number;
  batch_quantity_before: number;
  batch_quantity_after: number;
  transaction_date: string;
  reference_code: string | null;
  notes: string | null;
  recorded_by: string;
  created_at: string;
}

export interface InventoryTransactionListResponse {
  total: number;
  limit: number;
  offset: number;
  items: InventoryTransactionItem[];
}

export interface ReceiveStockResponse {
  batch: BatchItem;
  transaction: InventoryTransactionItem;
}

export interface ConsumptionPoint {
  date: string;
  facility_id: string;
  medicine_id: string;
  units_dispensed: number;
  closing_stock: number;
  usable_closing_stock: number;
  receipts: number;
  transfers_in: number;
  transfers_out: number;
  adjustment_losses: number;
  is_eligible_baseline_obs: boolean;
  exclusion_reason: string | null;
}

export interface ForecastPoint {
  date: string;
  predicted_units: number;
  lower_bound: number | null;
  upper_bound: number | null;
}

export interface ForecastResponse {
  medicine_id: string | null;
  medicine_name: string;
  facility_id: string | null;
  facility_name: string;
  methodology: "operational_baseline_estimate";
  status: ForecastStatus;
  accuracy_evaluated: boolean;
  latest_daily_date: string | null;
  requested_reference_date: string;
  current_calendar_date: string;
  data_staleness_days: number;
  is_stale_snapshot: boolean;
  stale_warning: string | null;
  history_days: number;
  horizon_days: number;
  forecast_window_start: string;
  forecast_window_end: string;
  eligible_observation_days: number;
  excluded_observation_days: number;
  excluded_stockout_days: number;
  excluded_recovery_days: number;
  baseline_daily_rate: number | null;
  projected_total: number | null;
  uncertainty_lower_total: number | null;
  uncertainty_upper_total: number | null;
  residual_censoring_note: string;
  limitations: string[];
  historical_series: ConsumptionPoint[];
  forecast_series: ForecastPoint[];
}

export interface StockoutEventItem {
  id: number;
  facility_id: string;
  facility_code: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  start_date: string;
  end_date: string | null;
  stockout_days: number;
  estimated_unmet_units: number | null;
  cause: string;
  notes: string | null;
  is_open: boolean;
  created_at: string;
}

export interface StockoutWatchlistItem {
  facility_id: string;
  facility_code: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  category: string;
  usable_stock: number;
  pending_in_units: number;
  trailing_daily_use: number | null;
  eligible_observation_days: number;
  days_of_stock: number | null;
  depletion_estimate_date: string | null;
  safety_buffer_days: number;
  risk_tier: RiskTier | null;
  has_open_stockout: boolean;
  explanation: string;
  recommended_action: string;
}

export interface StockoutIntelligenceResponse {
  reference_date: string;
  watchlist_total: number;
  watchlist: StockoutWatchlistItem[];
  events_total: number;
  limit: number;
  offset: number;
  events: StockoutEventItem[];
}

export interface ExpiryBatchItem {
  id: number;
  facility_id: string;
  facility_code: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  batch_number: string;
  quantity_on_hand: number;
  quantity_reserved: number;
  usable_quantity: number;
  expiry_date: string | null;
  received_date: string;
  days_until_expiry: number | null;
  status: string;
  cohort: ExpiryCohort;
  quarantined_at: string | null;
  reviewed_at: string | null;
  fefo_priority_rank: number;
}

export interface ExpirySummaryBucket {
  key_id: string;
  label: string;
  expired_units: number;
  expiring_30d_units: number;
  expiring_60d_units: number;
  quarantined_units: number;
  reviewed_batches: number;
  unreviewed_at_risk_batches: number;
}

export interface ExpiryIntelligenceResponse {
  reference_date: string;
  window_days: number | null;
  expired_batches_count: number;
  expiring_30d_count: number;
  expiring_60d_count: number;
  expiring_90d_count: number;
  quarantined_count: number;
  reviewed_count: number;
  by_facility: ExpirySummaryBucket[];
  by_medicine: ExpirySummaryBucket[];
  total: number;
  limit: number;
  offset: number;
  items: ExpiryBatchItem[];
}

export interface ReviewBatchResponse {
  batch: ExpiryBatchItem;
  message: string;
}

export interface ProcurementRecommendationItem {
  facility_id: string;
  facility_code: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  category: string;
  supplier_id: string;
  supplier_name: string;
  expected_lead_time_days: number;
  action_type: ActionType;
  source_facility_id: string | null;
  usable_stock: number;
  incoming_transfer_units: number;
  outstanding_po_units: number;
  net_position: number;
  trailing_daily_use: number;
  coverage_days: number;
  safety_buffer_days: number;
  target_coverage_days: number;
  recommended_units: number;
  depot_available_units: number;
  explanation: string;
  existing_draft_id: number | null;
}

export interface ProcurementRecommendationsResponse {
  reference_date: string;
  total: number;
  items: ProcurementRecommendationItem[];
}

export interface ProcurementDraftOut {
  id: number;
  facility_id: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  source_facility_id: string | null;
  action_type: ActionType;
  recommended_units: number;
  draft_units: number;
  status: DraftStatus;
  updated_at: string;
}

export interface ProcurementDraftListResponse {
  total: number;
  items: ProcurementDraftOut[];
}

export interface SubmitDraftsResponse {
  submitted_count: number;
  authorised_by: string;
  items: ProcurementDraftOut[];
}

export interface PurchaseOrderOut {
  id: number;
  order_number: string;
  facility_id: string;
  medicine_id: string;
  medicine_name: string;
  supplier_id: string;
  supplier_name: string;
  received_batch_id: number | null;
  ordered_date: string;
  expected_delivery_date: string;
  actual_delivery_date: string | null;
  quantity_ordered: number;
  quantity_delivered: number | null;
  outstanding_quantity: number;
  status: string;
  created_at: string;
}

export interface PurchaseOrderListResponse {
  total: number;
  limit: number;
  offset: number;
  items: PurchaseOrderOut[];
}

export interface RedistributionRecommendationItem {
  source_facility_id: string;
  source_facility_code: string;
  source_facility_name: string;
  target_facility_id: string;
  target_facility_code: string;
  target_facility_name: string;
  medicine_id: string;
  medicine_name: string;
  source_usable_stock: number;
  source_reserved_buffer: number;
  source_transferable_units: number;
  target_usable_stock: number;
  target_pending_in: number;
  target_trailing_daily_use: number;
  target_coverage_days: number;
  recommended_units: number;
  eligible_fefo_batch_id: number;
  eligible_batch_number: string;
  eligible_batch_expiry: string;
  safety_margin_days: number;
  explanation: string;
}

export interface RedistributionRecommendationsResponse {
  reference_date: string;
  total: number;
  items: RedistributionRecommendationItem[];
}

export interface StockTransferOut {
  id: number;
  source_facility_id: string;
  target_facility_id: string;
  medicine_id: string;
  medicine_name: string;
  source_batch_id: number | null;
  destination_batch_id: number | null;
  quantity: number;
  status: string;
  request_group_id: string | null;
  authorised_by: string | null;
  requested_at: string;
  authorised_at: string | null;
  dispatched_at: string | null;
  completed_at: string | null;
}

export interface StockTransferListResponse {
  total: number;
  limit: number;
  offset: number;
  items: StockTransferOut[];
}

export interface ActivityLogOut {
  id: number;
  event_type: string;
  title: string;
  detail: string;
  facility_id: string | null;
  medicine_id: string | null;
  created_at: string;
}

export interface ActivityLogListResponse {
  total: number;
  limit: number;
  offset: number;
  items: ActivityLogOut[];
}

export interface ReportSummaryResponse {
  kind: ReportKind;
  title: string;
  reference_date: string;
  columns: string[];
  rows: (string | number | null)[][];
  row_count: number;
}

export interface SettingsInfoResponse {
  app_name: string;
  app_version: string;
  environment: string;
  read_only_mode: boolean;
  snapshot_date: string;
  current_calendar_date: string;
  data_staleness_days: number;
  history_days: number;
  dataset_name: string;
  dataset_version: string;
  transfer_safety_margin_days: number;
  default_safety_buffer_days: number;
  default_target_coverage_days: number;
  default_expiry_alert_days: number;
}
