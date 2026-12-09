import type {
  ActionType,
  ActivityLogListResponse,
  ActivityLogOut,
  BatchItem,
  BatchListResponse,
  CategoryCoverageItem,
  DashboardAlertItem,
  DashboardOverviewResponse,
  DraftStatus,
  ExpiryBatchItem,
  ExpiryCohort,
  ExpiryIntelligenceResponse,
  ExpirySummaryBucket,
  FacilityListResponse,
  FacilityMedicinePosition,
  FacilityStockSummary,
  ForecastPoint,
  ForecastResponse,
  InventoryTransactionItem,
  InventoryTransactionListResponse,
  MedicineDetailResponse,
  MedicineListResponse,
  MedicineNetworkSummary,
  ProcurementDraftListResponse,
  ProcurementDraftOut,
  ProcurementRecommendationItem,
  ProcurementRecommendationsResponse,
  PurchaseOrderListResponse,
  PurchaseOrderOut,
  ReceiveStockRequest,
  ReceiveStockResponse,
  RedistributionRecommendationItem,
  RedistributionRecommendationsResponse,
  ReportKind,
  ReportSummaryResponse,
  ReviewBatchResponse,
  RiskTier,
  SettingsInfoResponse,
  SnapshotStatusResponse,
  StockTransferListResponse,
  StockTransferOut,
  StockoutEventItem,
  StockoutIntelligenceResponse,
  StockoutWatchlistItem,
  SubmitDraftsResponse,
  SupplierListResponse,
  SupplierSummary,
} from "../api/types";
import { addDaysIso, todayIsoDate } from "../workspace";

const DEPOT_ID = "depot-01";
const SAFETY_MARGIN_DAYS = 7;
const MIN_ELIGIBLE_OBS = 3;
const TRAILING_WINDOW_DAYS = 28;
const TRANSIT_DAYS: Record<string, number> = {
  "phc-01": 1,
  "phc-02": 1,
  "phc-03": 1,
  "phc-04": 2,
};

type DemoFacilitySeed = {
  id: string;
  code: string;
  name: string;
  facility_type: "district_depot" | "phc";
  parent_facility_id: string | null;
  region: string;
};

type DemoSupplierSeed = {
  id: string;
  code: string;
  name: string;
  region: string;
  expected_lead_time_days: number;
  lead_time_std_days: number;
};

type DemoMedicineSeed = {
  id: string;
  name: string;
  category: string;
  unit: string;
  preferred_supplier_id: string;
  safety_buffer_days: number;
  target_coverage_days: number;
  expiry_alert_days: number;
  is_essential: boolean;
  base_phc_rates: Record<string, number>;
};

type DemoBatchRecord = {
  id: number;
  facility_id: string;
  medicine_id: string;
  batch_number: string;
  quantity_on_hand: number;
  quantity_reserved: number;
  expiry_date: string | null;
  received_date: string;
  status: string;
  quarantined_at: string | null;
  reviewed_at: string | null;
};

type DemoStockoutRecord = {
  id: number;
  facility_id: string;
  medicine_id: string;
  start_date: string;
  end_date: string | null;
  stockout_days: number;
  estimated_unmet_units: number | null;
  cause: string;
  notes: string | null;
};

type DemoDraftRecord = {
  id: number;
  facility_id: string;
  medicine_id: string;
  source_facility_id: string | null;
  action_type: ActionType;
  recommended_units: number;
  draft_units: number;
  status: DraftStatus;
  updated_at: string;
};

type DemoDailyPoint = {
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
};

type DemoStore = {
  referenceDate: string;
  facilities: DemoFacilitySeed[];
  suppliers: DemoSupplierSeed[];
  medicines: DemoMedicineSeed[];
  batches: DemoBatchRecord[];
  purchaseOrders: PurchaseOrderOut[];
  transfers: StockTransferOut[];
  stockoutEvents: DemoStockoutRecord[];
  drafts: DemoDraftRecord[];
  transactions: InventoryTransactionItem[];
  activityLogs: ActivityLogOut[];
  consumption: DemoDailyPoint[];
  nextBatchId: number;
  nextTxId: number;
  nextDraftId: number;
  nextTransferId: number;
  nextActivityId: number;
};

const FACILITIES: DemoFacilitySeed[] = [
  { id: "depot-01", code: "DEP-01", name: "District Medical Depot", facility_type: "district_depot", parent_facility_id: null, region: "Central District" },
  { id: "phc-01", code: "PHC-01", name: "Northview Primary Health Centre", facility_type: "phc", parent_facility_id: "depot-01", region: "North Zone" },
  { id: "phc-02", code: "PHC-02", name: "Riverbend Clinic", facility_type: "phc", parent_facility_id: "depot-01", region: "River Valley" },
  { id: "phc-03", code: "PHC-03", name: "Hillcrest Community Clinic", facility_type: "phc", parent_facility_id: "depot-01", region: "Highland" },
  { id: "phc-04", code: "PHC-04", name: "Eastgate Health Post", facility_type: "phc", parent_facility_id: "depot-01", region: "East Sector" },
];

const SUPPLIERS: DemoSupplierSeed[] = [
  { id: "sup-a", code: "SUP-A", name: "MedCore Pharma Logistics", region: "Metro Hub", expected_lead_time_days: 5, lead_time_std_days: 1.2 },
  { id: "sup-b", code: "SUP-B", name: "Apex BioSupply Corp", region: "South Corridor", expected_lead_time_days: 8, lead_time_std_days: 2.1 },
  { id: "sup-c", code: "SUP-C", name: "Lifeline Generics Ltd", region: "West Depot", expected_lead_time_days: 6, lead_time_std_days: 1.5 },
];

const MEDICINES: DemoMedicineSeed[] = [
  {
    id: "amx",
    name: "Amoxicillin 500mg",
    category: "Antibiotic",
    unit: "capsule",
    preferred_supplier_id: "sup-a",
    safety_buffer_days: 7,
    target_coverage_days: 28,
    expiry_alert_days: 60,
    is_essential: true,
    base_phc_rates: { "phc-01": 46, "phc-02": 32, "phc-03": 24, "phc-04": 36 },
  },
  {
    id: "met",
    name: "Metformin 500mg",
    category: "Chronic Care",
    unit: "tablet",
    preferred_supplier_id: "sup-b",
    safety_buffer_days: 7,
    target_coverage_days: 28,
    expiry_alert_days: 60,
    is_essential: true,
    base_phc_rates: { "phc-01": 34, "phc-02": 28, "phc-03": 26, "phc-04": 38 },
  },
  {
    id: "sal",
    name: "Salbutamol Inhaler",
    category: "Respiratory",
    unit: "inhaler",
    preferred_supplier_id: "sup-c",
    safety_buffer_days: 7,
    target_coverage_days: 28,
    expiry_alert_days: 60,
    is_essential: true,
    base_phc_rates: { "phc-01": 14, "phc-02": 18, "phc-03": 10, "phc-04": 12 },
  },
  {
    id: "ato",
    name: "Atorvastatin 20mg",
    category: "Cardiovascular",
    unit: "tablet",
    preferred_supplier_id: "sup-b",
    safety_buffer_days: 7,
    target_coverage_days: 28,
    expiry_alert_days: 60,
    is_essential: true,
    base_phc_rates: { "phc-01": 22, "phc-02": 20, "phc-03": 24, "phc-04": 16 },
  },
  {
    id: "par",
    name: "Paracetamol 500mg",
    category: "Analgesic",
    unit: "tablet",
    preferred_supplier_id: "sup-a",
    safety_buffer_days: 7,
    target_coverage_days: 28,
    expiry_alert_days: 60,
    is_essential: true,
    base_phc_rates: { "phc-01": 52, "phc-02": 40, "phc-03": 36, "phc-04": 44 },
  },
  {
    id: "ins",
    name: "Insulin Glargine",
    category: "Cold Chain",
    unit: "vial",
    preferred_supplier_id: "sup-b",
    safety_buffer_days: 7,
    target_coverage_days: 28,
    expiry_alert_days: 60,
    is_essential: true,
    base_phc_rates: { "phc-01": 12, "phc-02": 11, "phc-03": 9, "phc-04": 10 },
  },
];

function diffDays(laterIso: string, earlierIso: string): number {
  const a = Date.parse(`${laterIso}T00:00:00Z`);
  const b = Date.parse(`${earlierIso}T00:00:00Z`);
  return Math.round((a - b) / 86_400_000);
}

function isBatchUsableOn(b: DemoBatchRecord, refDate: string): boolean {
  if (b.status !== "active" || b.received_date > refDate) return false;
  if (b.expiry_date !== null && b.expiry_date <= refDate) return false;
  if (b.quarantined_at !== null && b.quarantined_at <= refDate) return false;
  return b.quantity_on_hand - b.quantity_reserved > 0;
}

function batchUsableQty(b: DemoBatchRecord, refDate: string): number {
  if (!isBatchUsableOn(b, refDate)) return 0;
  return Math.max(0, b.quantity_on_hand - b.quantity_reserved);
}

function classifyBatch(b: DemoBatchRecord, refDate: string): [ExpiryCohort, number | null] {
  if (!b.expiry_date) return ["missing_expiry", null];
  const daysLeft = diffDays(b.expiry_date, refDate);
  if (b.status === "quarantined" && (b.quarantined_at === null || b.quarantined_at <= refDate)) {
    return ["quarantined", daysLeft];
  }
  if (b.status === "expired" || daysLeft <= 0) return ["expired", daysLeft];
  if (daysLeft <= 30) return ["expiring_30d", daysLeft];
  if (daysLeft <= 60) return ["expiring_60d", daysLeft];
  if (daysLeft <= 90) return ["expiring_90d", daysLeft];
  return ["healthy", daysLeft];
}

function outstandingPoUnits(po: PurchaseOrderOut): number {
  if (po.status === "ordered" || po.status === "in_transit" || po.status === "delayed") {
    return Math.max(0, po.quantity_ordered - (po.quantity_delivered ?? 0));
  }
  return 0;
}

function createSeededDemoStore(): DemoStore {
  const ref = todayIsoDate();
  const delayedPoNumber = `PO-${ref.slice(0, 4)}-884`;
  const createdTs = `${ref}T08:00:00Z`;

  const batches: DemoBatchRecord[] = [
    // Depot-01 central stocks
    { id: 1, facility_id: "depot-01", medicine_id: "amx", batch_number: "AMX-D-201", quantity_on_hand: 2400, quantity_reserved: 0, expiry_date: addDaysIso(ref, 195), received_date: addDaysIso(ref, -42), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 2, facility_id: "depot-01", medicine_id: "met", batch_number: "MET-D-118", quantity_on_hand: 180, quantity_reserved: 0, expiry_date: addDaysIso(ref, 140), received_date: addDaysIso(ref, -65), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 3, facility_id: "depot-01", medicine_id: "sal", batch_number: "SAL-D-309", quantity_on_hand: 420, quantity_reserved: 0, expiry_date: addDaysIso(ref, 165), received_date: addDaysIso(ref, -30), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 4, facility_id: "depot-01", medicine_id: "ato", batch_number: "ATO-D-412", quantity_on_hand: 950, quantity_reserved: 0, expiry_date: addDaysIso(ref, 210), received_date: addDaysIso(ref, -25), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 5, facility_id: "depot-01", medicine_id: "par", batch_number: "PAR-D-515", quantity_on_hand: 2800, quantity_reserved: 0, expiry_date: addDaysIso(ref, 260), received_date: addDaysIso(ref, -21), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 6, facility_id: "depot-01", medicine_id: "ins", batch_number: "INS-D-611", quantity_on_hand: 860, quantity_reserved: 0, expiry_date: addDaysIso(ref, 180), received_date: addDaysIso(ref, -18), status: "active", quarantined_at: null, reviewed_at: null },

    // PHC-01 Northview
    { id: 7, facility_id: "phc-01", medicine_id: "amx", batch_number: "AMX-P1-04", quantity_on_hand: 165, quantity_reserved: 0, expiry_date: addDaysIso(ref, 105), received_date: addDaysIso(ref, -28), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 8, facility_id: "phc-01", medicine_id: "met", batch_number: "MET-P1-19", quantity_on_hand: 880, quantity_reserved: 0, expiry_date: addDaysIso(ref, 150), received_date: addDaysIso(ref, -24), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 9, facility_id: "phc-01", medicine_id: "sal", batch_number: "SAL-P1-07", quantity_on_hand: 340, quantity_reserved: 0, expiry_date: addDaysIso(ref, 130), received_date: addDaysIso(ref, -31), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 10, facility_id: "phc-01", medicine_id: "ato", batch_number: "ATO-P1-22", quantity_on_hand: 590, quantity_reserved: 0, expiry_date: addDaysIso(ref, 170), received_date: addDaysIso(ref, -15), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 11, facility_id: "phc-01", medicine_id: "par", batch_number: "PAR-P1-Q1", quantity_on_hand: 240, quantity_reserved: 0, expiry_date: addDaysIso(ref, 45), received_date: addDaysIso(ref, -55), status: "quarantined", quarantined_at: addDaysIso(ref, -4), reviewed_at: null },
    { id: 12, facility_id: "phc-01", medicine_id: "par", batch_number: "PAR-P1-09", quantity_on_hand: 1120, quantity_reserved: 0, expiry_date: addDaysIso(ref, 125), received_date: addDaysIso(ref, -12), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 13, facility_id: "phc-01", medicine_id: "ins", batch_number: "INS-P1-14", quantity_on_hand: 380, quantity_reserved: 0, expiry_date: addDaysIso(ref, 145), received_date: addDaysIso(ref, -14), status: "active", quarantined_at: null, reviewed_at: null },

    // PHC-02 Riverbend
    { id: 14, facility_id: "phc-02", medicine_id: "amx", batch_number: "AMX-P2-11", quantity_on_hand: 820, quantity_reserved: 0, expiry_date: addDaysIso(ref, 140), received_date: addDaysIso(ref, -19), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 15, facility_id: "phc-02", medicine_id: "met", batch_number: "MET-P2-08", quantity_on_hand: 760, quantity_reserved: 0, expiry_date: addDaysIso(ref, 155), received_date: addDaysIso(ref, -20), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 16, facility_id: "phc-02", medicine_id: "sal", batch_number: "SAL-P2-03", quantity_on_hand: 72, quantity_reserved: 0, expiry_date: addDaysIso(ref, 118), received_date: addDaysIso(ref, -36), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 17, facility_id: "phc-02", medicine_id: "ato", batch_number: "ATO-P2-12", quantity_on_hand: 220, quantity_reserved: 0, expiry_date: addDaysIso(ref, 132), received_date: addDaysIso(ref, -26), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 18, facility_id: "phc-02", medicine_id: "par", batch_number: "PAR-P2-31", quantity_on_hand: 480, quantity_reserved: 0, expiry_date: addDaysIso(ref, 52), received_date: addDaysIso(ref, -50), status: "active", quarantined_at: null, reviewed_at: `${ref}T07:15:00Z` },
    { id: 19, facility_id: "phc-02", medicine_id: "ins", batch_number: "INS-P2-EXP", quantity_on_hand: 65, quantity_reserved: 0, expiry_date: addDaysIso(ref, -9), received_date: addDaysIso(ref, -195), status: "expired", quarantined_at: null, reviewed_at: null },
    { id: 20, facility_id: "phc-02", medicine_id: "ins", batch_number: "INS-P2-18", quantity_on_hand: 340, quantity_reserved: 0, expiry_date: addDaysIso(ref, 160), received_date: addDaysIso(ref, -10), status: "active", quarantined_at: null, reviewed_at: null },

    // PHC-03 Hillcrest
    { id: 21, facility_id: "phc-03", medicine_id: "amx", batch_number: "AMX-P3-17", quantity_on_hand: 740, quantity_reserved: 0, expiry_date: addDaysIso(ref, 165), received_date: addDaysIso(ref, -22), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 22, facility_id: "phc-03", medicine_id: "met", batch_number: "MET-P3-12", quantity_on_hand: 710, quantity_reserved: 0, expiry_date: addDaysIso(ref, 175), received_date: addDaysIso(ref, -16), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 23, facility_id: "phc-03", medicine_id: "sal", batch_number: "SAL-P3-15", quantity_on_hand: 290, quantity_reserved: 0, expiry_date: addDaysIso(ref, 148), received_date: addDaysIso(ref, -24), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 24, facility_id: "phc-03", medicine_id: "ato", batch_number: "ATO-P3-05", quantity_on_hand: 210, quantity_reserved: 0, expiry_date: addDaysIso(ref, 24), received_date: addDaysIso(ref, -80), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 25, facility_id: "phc-03", medicine_id: "par", batch_number: "PAR-P3-28", quantity_on_hand: 980, quantity_reserved: 0, expiry_date: addDaysIso(ref, 190), received_date: addDaysIso(ref, -18), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 26, facility_id: "phc-03", medicine_id: "ins", batch_number: "INS-P3-21", quantity_on_hand: 285, quantity_reserved: 0, expiry_date: addDaysIso(ref, 172), received_date: addDaysIso(ref, -11), status: "active", quarantined_at: null, reviewed_at: null },

    // PHC-04 Eastgate
    { id: 27, facility_id: "phc-04", medicine_id: "amx", batch_number: "AMX-P4-09", quantity_on_hand: 910, quantity_reserved: 0, expiry_date: addDaysIso(ref, 152), received_date: addDaysIso(ref, -17), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 28, facility_id: "phc-04", medicine_id: "met", batch_number: "MET-P4-00", quantity_on_hand: 0, quantity_reserved: 0, expiry_date: addDaysIso(ref, 95), received_date: addDaysIso(ref, -45), status: "depleted", quarantined_at: null, reviewed_at: null },
    { id: 29, facility_id: "phc-04", medicine_id: "sal", batch_number: "SAL-P4-08", quantity_on_hand: 68, quantity_reserved: 0, expiry_date: addDaysIso(ref, 134), received_date: addDaysIso(ref, -29), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 30, facility_id: "phc-04", medicine_id: "ato", batch_number: "ATO-P4-14", quantity_on_hand: 480, quantity_reserved: 0, expiry_date: addDaysIso(ref, 185), received_date: addDaysIso(ref, -21), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 31, facility_id: "phc-04", medicine_id: "par", batch_number: "PAR-P4-19", quantity_on_hand: 620, quantity_reserved: 0, expiry_date: addDaysIso(ref, 145), received_date: addDaysIso(ref, -19), status: "active", quarantined_at: null, reviewed_at: null },
    { id: 32, facility_id: "phc-04", medicine_id: "ins", batch_number: "INS-P4-16", quantity_on_hand: 310, quantity_reserved: 0, expiry_date: addDaysIso(ref, 168), received_date: addDaysIso(ref, -13), status: "active", quarantined_at: null, reviewed_at: null },
  ];

  const stockoutEvents: DemoStockoutRecord[] = [
    {
      id: 1,
      facility_id: "phc-04",
      medicine_id: "met",
      start_date: addDaysIso(ref, -3),
      end_date: null,
      stockout_days: 4,
      estimated_unmet_units: 148,
      cause: "supplier_delay",
      notes: `${delayedPoNumber} delayed at regional distributor while clinic Metformin reserves exhausted.`,
    },
    {
      id: 2,
      facility_id: "phc-01",
      medicine_id: "par",
      start_date: addDaysIso(ref, -18),
      end_date: addDaysIso(ref, -15),
      stockout_days: 4,
      estimated_unmet_units: 192,
      cause: "expiry_quarantine",
      notes: "Damaged lot PAR-P1-Q1 quarantined at episode start before emergency replenishment arrived.",
    },
    {
      id: 3,
      facility_id: "phc-02",
      medicine_id: "sal",
      start_date: addDaysIso(ref, -39),
      end_date: addDaysIso(ref, -37),
      stockout_days: 3,
      estimated_unmet_units: 54,
      cause: "under_order",
      notes: "Prior replenishment cycle fell below respiratory seasonal demand.",
    },
  ];

  const purchaseOrders: PurchaseOrderOut[] = [
    {
      id: 1,
      order_number: delayedPoNumber,
      facility_id: "depot-01",
      medicine_id: "met",
      medicine_name: "Metformin 500mg",
      supplier_id: "sup-b",
      supplier_name: "Apex BioSupply Corp",
      received_batch_id: null,
      ordered_date: addDaysIso(ref, -14),
      expected_delivery_date: addDaysIso(ref, -2),
      actual_delivery_date: null,
      quantity_ordered: 1200,
      quantity_delivered: 0,
      outstanding_quantity: 1200,
      status: "delayed",
      created_at: `${addDaysIso(ref, -14)}T09:30:00Z`,
    },
    {
      id: 2,
      order_number: `PO-${ref.slice(0, 4)}-891`,
      facility_id: "phc-02",
      medicine_id: "sal",
      medicine_name: "Salbutamol Inhaler",
      supplier_id: "sup-c",
      supplier_name: "Lifeline Generics Ltd",
      received_batch_id: null,
      ordered_date: addDaysIso(ref, -4),
      expected_delivery_date: addDaysIso(ref, 2),
      actual_delivery_date: null,
      quantity_ordered: 250,
      quantity_delivered: 0,
      outstanding_quantity: 250,
      status: "in_transit",
      created_at: `${addDaysIso(ref, -4)}T10:15:00Z`,
    },
    {
      id: 3,
      order_number: `PO-${ref.slice(0, 4)}-879`,
      facility_id: "depot-01",
      medicine_id: "amx",
      medicine_name: "Amoxicillin 500mg",
      supplier_id: "sup-a",
      supplier_name: "MedCore Pharma Logistics",
      received_batch_id: 1,
      ordered_date: addDaysIso(ref, -47),
      expected_delivery_date: addDaysIso(ref, -42),
      actual_delivery_date: addDaysIso(ref, -42),
      quantity_ordered: 2400,
      quantity_delivered: 2400,
      outstanding_quantity: 0,
      status: "delivered",
      created_at: `${addDaysIso(ref, -47)}T08:40:00Z`,
    },
  ];

  const transfers: StockTransferOut[] = [
    {
      id: 1,
      source_facility_id: "depot-01",
      target_facility_id: "phc-02",
      medicine_id: "ato",
      medicine_name: "Atorvastatin 20mg",
      source_batch_id: 4,
      destination_batch_id: null,
      quantity: 180,
      status: "in_transit",
      request_group_id: "REQ-DEMO-101",
      authorised_by: "Regional Coordinator",
      requested_at: `${addDaysIso(ref, -1)}T11:20:00Z`,
      authorised_at: `${addDaysIso(ref, -1)}T12:05:00Z`,
      dispatched_at: `${addDaysIso(ref, -1)}T14:10:00Z`,
      completed_at: null,
    },
    {
      id: 2,
      source_facility_id: "depot-01",
      target_facility_id: "phc-01",
      medicine_id: "par",
      medicine_name: "Paracetamol 500mg",
      source_batch_id: 5,
      destination_batch_id: 12,
      quantity: 900,
      status: "completed",
      request_group_id: "REQ-DEMO-092",
      authorised_by: "Regional Coordinator",
      requested_at: `${addDaysIso(ref, -14)}T09:00:00Z`,
      authorised_at: `${addDaysIso(ref, -14)}T09:40:00Z`,
      dispatched_at: `${addDaysIso(ref, -13)}T07:30:00Z`,
      completed_at: `${addDaysIso(ref, -12)}T10:15:00Z`,
    },
  ];

  const drafts: DemoDraftRecord[] = [
    {
      id: 1,
      facility_id: "phc-01",
      medicine_id: "amx",
      source_facility_id: "depot-01",
      action_type: "redistribution",
      recommended_units: 1169,
      draft_units: 1169,
      status: "draft",
      updated_at: createdTs,
    },
  ];

  const activityLogs: ActivityLogOut[] = [
    {
      id: 1,
      event_type: "stockout_opened",
      title: "Metformin 500mg outage flagged",
      detail: `Eastgate Health Post (PHC-04) reached 0 usable units while ${delayedPoNumber} is delayed.`,
      facility_id: "phc-04",
      medicine_id: "met",
      created_at: `${addDaysIso(ref, -3)}T09:10:00Z`,
    },
    {
      id: 2,
      event_type: "batch_quarantined",
      title: "Paracetamol lot quarantined",
      detail: "PAR-P1-Q1 (240 units) at Northview PHC isolated from usable inventory.",
      facility_id: "phc-01",
      medicine_id: "par",
      created_at: `${addDaysIso(ref, -4)}T14:25:00Z`,
    },
    {
      id: 3,
      event_type: "transfer_dispatched",
      title: "Depot transfer dispatched",
      detail: "180 units Atorvastatin 20mg dispatched from DEP-01 to PHC-02.",
      facility_id: "phc-02",
      medicine_id: "ato",
      created_at: `${addDaysIso(ref, -1)}T14:10:00Z`,
    },
    {
      id: 4,
      event_type: "batch_reviewed",
      title: "Near-expiry batch reviewed",
      detail: "PAR-P2-31 (480 units) inspected without changing usable counts.",
      facility_id: "phc-02",
      medicine_id: "par",
      created_at: `${ref}T07:15:00Z`,
    },
  ];

  // Deterministic 90-day daily consumption ledger per facility x medicine
  const consumption: DemoDailyPoint[] = [];
  const weekdayFactors = [1.06, 1.04, 1.01, 0.99, 1.05, 0.94, 0.91];
  for (let offset = 89; offset >= 0; offset--) {
    const d = addDaysIso(ref, -offset);
    const wd = new Date(`${d}T00:00:00Z`).getUTCDay();
    for (const fac of FACILITIES) {
      for (const med of MEDICINES) {
        if (fac.facility_type === "district_depot") {
          consumption.push({
            date: d,
            facility_id: fac.id,
            medicine_id: med.id,
            units_dispensed: 0,
            closing_stock: 1200,
            usable_closing_stock: 1200,
            receipts: offset === 42 && med.id === "amx" ? 2400 : 0,
            transfers_in: 0,
            transfers_out: offset === 1 && med.id === "ato" ? 180 : 0,
            adjustment_losses: 0,
          });
          continue;
        }
        const base = med.base_phc_rates[fac.id] ?? 20;
        const hash = ((d.charCodeAt(8) * 13 + d.charCodeAt(9) * 7 + fac.id.charCodeAt(4) * 5 + med.id.charCodeAt(0)) % 7) - 3;
        const ev = stockoutEvents.find(
          (e) => e.facility_id === fac.id && e.medicine_id === med.id && d >= e.start_date && d <= (e.end_date ?? ref),
        );
        const dispensed = ev ? 0 : Math.max(2, Math.round(base * weekdayFactors[wd] + hash));
        const usableClosing = ev ? 0 : Math.max(base * 4, Math.round(base * (14 - (offset % 5))));
        consumption.push({
          date: d,
          facility_id: fac.id,
          medicine_id: med.id,
          units_dispensed: dispensed,
          closing_stock: usableClosing + (fac.id === "phc-01" && med.id === "par" && offset <= 4 ? 240 : 0),
          usable_closing_stock: usableClosing,
          receipts: 0,
          transfers_in: fac.id === "phc-01" && med.id === "par" && offset === 12 ? 900 : 0,
          transfers_out: 0,
          adjustment_losses: 0,
        });
      }
    }
  }

  return {
    referenceDate: ref,
    facilities: FACILITIES,
    suppliers: SUPPLIERS,
    medicines: MEDICINES,
    batches,
    purchaseOrders,
    transfers,
    stockoutEvents,
    drafts,
    transactions: [],
    activityLogs,
    consumption,
    nextBatchId: 33,
    nextTxId: 1,
    nextDraftId: 2,
    nextTransferId: 3,
    nextActivityId: 5,
  };
}

let store: DemoStore = createSeededDemoStore();

export function resetDemoStore(): void {
  store = createSeededDemoStore();
}

function assessDemoEligibility(
  rows: DemoDailyPoint[],
  windowStart: string,
  refDate: string,
): Array<{ point: DemoDailyPoint; eligible: boolean; reason: string | null }> {
  const facTypeById = Object.fromEntries(store.facilities.map((f) => [f.id, f.facility_type]));
  const prevUsable = new Map<string, number>();
  for (const r of rows) {
    prevUsable.set(`${r.facility_id}:${r.medicine_id}:${r.date}`, r.usable_closing_stock);
  }
  const res: Array<{ point: DemoDailyPoint; eligible: boolean; reason: string | null }> = [];
  for (const r of rows) {
    if (r.date < windowStart || r.date > refDate) continue;
    if (facTypeById[r.facility_id] !== "phc") {
      res.push({ point: r, eligible: false, reason: "non_dispensing_depot" });
      continue;
    }
    if (r.usable_closing_stock <= 0) {
      res.push({ point: r, eligible: false, reason: "zero_usable_closing_stock" });
      continue;
    }
    const overlap = store.stockoutEvents.some(
      (e) =>
        e.facility_id === r.facility_id &&
        e.medicine_id === r.medicine_id &&
        r.date >= e.start_date &&
        r.date <= (e.end_date ?? refDate),
    );
    if (overlap) {
      res.push({ point: r, eligible: false, reason: "stockout_event_overlap" });
      continue;
    }
    const prevDay = addDaysIso(r.date, -1);
    if (prevUsable.get(`${r.facility_id}:${r.medicine_id}:${prevDay}`) === 0) {
      res.push({ point: r, eligible: false, reason: "post_stockout_recovery_boundary" });
      continue;
    }
    res.push({ point: r, eligible: true, reason: null });
  }
  return res;
}

function computeTrailingRates(): Map<string, { rate: number | null; obsDays: number }> {
  const ref = store.referenceDate;
  const winStart = addDaysIso(ref, -(TRAILING_WINDOW_DAYS - 1));
  const assessed = assessDemoEligibility(store.consumption, winStart, ref);
  const grouped = new Map<string, number[]>();
  for (const item of assessed) {
    if (!item.eligible) continue;
    const k = `${item.point.facility_id}:${item.point.medicine_id}`;
    const arr = grouped.get(k) ?? [];
    arr.push(item.point.units_dispensed);
    grouped.set(k, arr);
  }
  const out = new Map<string, { rate: number | null; obsDays: number }>();
  for (const fac of store.facilities) {
    if (fac.facility_type !== "phc") continue;
    for (const med of store.medicines) {
      const k = `${fac.id}:${med.id}`;
      const vals = grouped.get(k) ?? [];
      out.set(k, {
        rate: vals.length >= MIN_ELIGIBLE_OBS ? vals.reduce((a, b) => a + b, 0) / vals.length : null,
        obsDays: vals.length,
      });
    }
  }
  return out;
}

function deriveRiskTier(params: {
  usable: number;
  coverage: number | null;
  safetyBuffer: number;
  targetCoverage: number;
  hasOpenStockout: boolean;
  effectiveCoverage?: number | null;
  incomingUnits?: number;
  leadTimeDays?: number;
}): RiskTier | null {
  if (params.hasOpenStockout) return "Critical";
  if (params.coverage === null) return null;
  if (params.usable === 0) return "Critical";
  if (params.coverage < params.safetyBuffer) {
    if (
      (params.incomingUnits ?? 0) > 0 &&
      params.effectiveCoverage !== null &&
      params.effectiveCoverage !== undefined &&
      params.effectiveCoverage >= params.safetyBuffer
    ) {
      return "High";
    }
    return "Critical";
  }
  const mid = (params.safetyBuffer + params.targetCoverage) / 2;
  if (params.coverage < mid) return "High";
  if (
    (params.incomingUnits ?? 0) === 0 &&
    params.leadTimeDays !== undefined &&
    params.coverage < params.leadTimeDays
  ) {
    return "High";
  }
  if (params.coverage < params.targetCoverage) return "Medium";
  return "Low";
}

function toBatchItem(b: DemoBatchRecord): BatchItem {
  const fac = store.facilities.find((f) => f.id === b.facility_id)!;
  const med = store.medicines.find((m) => m.id === b.medicine_id)!;
  return {
    id: b.id,
    facility_id: b.facility_id,
    facility_code: fac.code,
    facility_name: fac.name,
    medicine_id: b.medicine_id,
    medicine_name: med.name,
    batch_number: b.batch_number,
    quantity_on_hand: b.quantity_on_hand,
    quantity_reserved: b.quantity_reserved,
    usable_quantity: batchUsableQty(b, store.referenceDate),
    expiry_date: b.expiry_date,
    received_date: b.received_date,
    days_until_expiry: b.expiry_date ? diffDays(b.expiry_date, store.referenceDate) : null,
    status: b.status,
    quarantined_at: b.quarantined_at,
    reviewed_at: b.reviewed_at,
  };
}

function buildMedicineSummaries(): MedicineNetworkSummary[] {
  const ref = store.referenceDate;
  const rates = computeTrailingRates();
  const supById = Object.fromEntries(store.suppliers.map((s) => [s.id, s]));

  return store.medicines.map((med) => {
    const validRates: number[] = [];
    let openCount = 0;
    const positions: FacilityMedicinePosition[] = store.facilities.map((fac) => {
      const fmBatches = store.batches.filter(
        (b) => b.facility_id === fac.id && b.medicine_id === med.id && b.received_date <= ref,
      );
      const phys = fmBatches
        .filter((b) => b.status === "active" || b.status === "quarantined")
        .reduce((s, b) => s + b.quantity_on_hand, 0);
      const usable = fmBatches.reduce((s, b) => s + batchUsableQty(b, ref), 0);
      const reserved = fmBatches.reduce((s, b) => s + b.quantity_reserved, 0);
      const quarantined = fmBatches
        .filter((b) => b.status === "quarantined" && (b.quarantined_at === null || b.quarantined_at <= ref))
        .reduce((s, b) => s + b.quantity_on_hand, 0);
      const hasOpen = store.stockoutEvents.some(
        (e) => e.facility_id === fac.id && e.medicine_id === med.id && e.end_date === null && e.start_date <= ref,
      );
      if (hasOpen) openCount += 1;
      const rInfo = rates.get(`${fac.id}:${med.id}`);
      const rateRaw = fac.facility_type === "phc" ? (rInfo?.rate ?? null) : null;
      if (rateRaw !== null) validRates.push(rateRaw);
      const cov = rateRaw !== null && rateRaw > 0 ? Number((usable / rateRaw).toFixed(1)) : null;

      return {
        facility_id: fac.id,
        facility_code: fac.code,
        facility_name: fac.name,
        facility_type: fac.facility_type,
        physical_stock: phys,
        usable_stock: usable,
        reserved_stock: reserved,
        quarantined_stock: quarantined,
        trailing_daily_use: rateRaw !== null ? Number(rateRaw.toFixed(2)) : null,
        uncensored_days: rInfo?.obsDays ?? 0,
        coverage_days: cov,
        has_open_stockout: hasOpen,
      };
    });

    const netPhys = positions.reduce((s, p) => s + p.physical_stock, 0);
    const netUsable = positions.reduce((s, p) => s + p.usable_stock, 0);
    const netReserved = positions.reduce((s, p) => s + p.reserved_stock, 0);
    const netQuar = positions.reduce((s, p) => s + p.quarantined_stock, 0);

    const activeBatches = store.batches
      .filter((b) => b.medicine_id === med.id && isBatchUsableOn(b, ref))
      .sort((a, b) => (a.expiry_date ?? "9999").localeCompare(b.expiry_date ?? "9999") || a.id - b.id);
    const quarBatches = store.batches.filter(
      (b) =>
        b.medicine_id === med.id &&
        b.status === "quarantined" &&
        b.quantity_on_hand > 0 &&
        b.received_date <= ref,
    );
    const earliest = activeBatches[0] ?? null;
    const netDaily = validRates.length ? Number(validRates.reduce((a, b) => a + b, 0).toFixed(2)) : null;
    const netCov = netDaily !== null && netDaily > 0 ? Number((netUsable / netDaily).toFixed(1)) : null;
    const targetUnits = netDaily !== null && netDaily > 0 ? Math.round(netDaily * med.target_coverage_days) : null;

    return {
      id: med.id,
      name: med.name,
      category: med.category,
      unit: med.unit,
      preferred_supplier_id: med.preferred_supplier_id,
      preferred_supplier_name: supById[med.preferred_supplier_id].name,
      safety_buffer_days: med.safety_buffer_days,
      target_coverage_days: med.target_coverage_days,
      expiry_alert_days: med.expiry_alert_days,
      is_essential: med.is_essential,
      reference_date: ref,
      physical_stock: netPhys,
      usable_stock: netUsable,
      reserved_stock: netReserved,
      quarantined_stock: netQuar,
      active_batch_count: activeBatches.length,
      quarantined_batch_count: quarBatches.length,
      earliest_expiry_batch: earliest?.batch_number ?? null,
      earliest_expiry_date: earliest?.expiry_date ?? null,
      trailing_daily_use: netDaily,
      coverage_days: netCov,
      target_stock_units: targetUnits,
      risk_tier: deriveRiskTier({
        usable: netUsable,
        coverage: netCov,
        safetyBuffer: med.safety_buffer_days,
        targetCoverage: med.target_coverage_days,
        hasOpenStockout: openCount > 0,
      }),
      open_stockout_count: openCount,
      facility_positions: positions,
    };
  });
}

function getFacilities(): FacilityListResponse {
  const ref = store.referenceDate;
  return {
    reference_date: ref,
    total: store.facilities.length,
    items: store.facilities.map((fac) => {
      const fBatches = store.batches.filter((b) => b.facility_id === fac.id && b.received_date <= ref);
      const phys = fBatches
        .filter((b) => b.status === "active" || b.status === "quarantined")
        .reduce((s, b) => s + b.quantity_on_hand, 0);
      const usable = fBatches.reduce((s, b) => s + batchUsableQty(b, ref), 0);
      const reserved = fBatches.reduce((s, b) => s + b.quantity_reserved, 0);
      const quar = fBatches
        .filter((b) => b.status === "quarantined" && (b.quarantined_at === null || b.quarantined_at <= ref))
        .reduce((s, b) => s + b.quantity_on_hand, 0);
      const activeCount = fBatches.filter((b) => isBatchUsableOn(b, ref)).length;
      const openSo = store.stockoutEvents.filter(
        (e) => e.facility_id === fac.id && e.end_date === null && e.start_date <= ref,
      ).length;
      return {
        id: fac.id,
        code: fac.code,
        name: fac.name,
        facility_type: fac.facility_type,
        parent_facility_id: fac.parent_facility_id,
        region: fac.region,
        is_active: true,
        physical_stock: phys,
        usable_stock: usable,
        reserved_stock: reserved,
        quarantined_stock: quar,
        active_batch_count: activeCount,
        open_stockout_count: openSo,
        created_at: `${addDaysIso(ref, -90)}T00:00:00Z`,
      };
    }),
  };
}

function getOverview(): DashboardOverviewResponse {
  const ref = store.referenceDate;
  const meds = buildMedicineSummaries();
  const facs = getFacilities().items;
  const totalPhys = meds.reduce((s, m) => s + m.physical_stock, 0);
  const totalUsable = meds.reduce((s, m) => s + m.usable_stock, 0);
  const totalReserved = meds.reduce((s, m) => s + m.reserved_stock, 0);
  const totalQuar = meds.reduce((s, m) => s + m.quarantined_stock, 0);
  const usablePct = totalPhys > 0 ? Number(((100 * totalUsable) / totalPhys).toFixed(1)) : null;

  const critical = meds.filter((m) => m.risk_tier === "Critical").length;
  const high = meds.filter((m) => m.risk_tier === "High").length;
  const medium = meds.filter((m) => m.risk_tier === "Medium").length;
  const low = meds.filter((m) => m.risk_tier === "Low").length;
  const unavailable = meds.filter((m) => m.risk_tier === null).length;

  const medById = Object.fromEntries(meds.map((m) => [m.id, m]));
  const nearExpiry = store.batches.filter((b) => {
    if (!isBatchUsableOn(b, ref) || !b.expiry_date) return false;
    const alertDays = medById[b.medicine_id]?.expiry_alert_days ?? 60;
    return diffDays(b.expiry_date, ref) <= alertDays;
  });
  const quarBatches = store.batches.filter(
    (b) => b.status === "quarantined" && b.quantity_on_hand > 0 && (b.quarantined_at === null || b.quarantined_at <= ref),
  );
  const openEvents = store.stockoutEvents.filter((e) => e.end_date === null && e.start_date <= ref);
  const openPos = store.purchaseOrders.filter((po) => outstandingPoUnits(po) > 0);
  const inTransitCount = store.transfers.filter((t) => t.status === "in_transit").length;

  const catBuckets = new Map<string, { meds: number; usable: number; phys: number; targetSum: number; cappedSum: number; hasTarget: number }>();
  for (const m of meds) {
    const cur = catBuckets.get(m.category) ?? { meds: 0, usable: 0, phys: 0, targetSum: 0, cappedSum: 0, hasTarget: 0 };
    cur.meds += 1;
    cur.usable += m.usable_stock;
    cur.phys += m.physical_stock;
    if (m.target_stock_units && m.target_stock_units > 0) {
      cur.hasTarget += 1;
      cur.targetSum += m.target_stock_units;
      cur.cappedSum += Math.min(m.usable_stock, m.target_stock_units);
    }
    catBuckets.set(m.category, cur);
  }
  const categoryCoverage: CategoryCoverageItem[] = Array.from(catBuckets.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([category, v]) => ({
      category,
      medicine_count: v.meds,
      usable_units: v.usable,
      physical_units: v.phys,
      target_stock_units: v.hasTarget > 0 ? v.targetSum : null,
      coverage_vs_target_pct: v.hasTarget > 0 && v.targetSum > 0 ? Number(((100 * v.cappedSum) / v.targetSum).toFixed(1)) : null,
    }));

  const alerts: DashboardAlertItem[] = [];
  for (const ev of openEvents) {
    alerts.push({
      id: `stockout-${ev.id}`,
      kind: "open_stockout",
      severity: "Critical",
      title: `${medById[ev.medicine_id]?.name ?? ev.medicine_id} out of usable stock at ${ev.facility_id}`,
      detail: `Cause: ${ev.cause} · ${ev.stockout_days} day(s)`,
      facility_id: ev.facility_id,
      medicine_id: ev.medicine_id,
      event_date: ev.start_date,
    });
  }
  for (const po of openPos) {
    if (po.status === "delayed") {
      alerts.push({
        id: `po-${po.id}`,
        kind: "delayed_purchase_order",
        severity: "High",
        title: `Delayed supplier PO ${po.order_number}`,
        detail: `${po.outstanding_quantity} units ${po.medicine_name} expected ${po.expected_delivery_date}`,
        facility_id: po.facility_id,
        medicine_id: po.medicine_id,
        event_date: po.expected_delivery_date,
      });
    }
  }
  for (const b of nearExpiry.slice(0, 4)) {
    const left = diffDays(b.expiry_date!, ref);
    alerts.push({
      id: `expiry-${b.id}`,
      kind: "near_expiry",
      severity: left <= 30 ? "High" : "Medium",
      title: `${medById[b.medicine_id]?.name ?? b.medicine_id} batch nearing expiry`,
      detail: `${b.quantity_on_hand} units · ${b.batch_number} expires ${b.expiry_date}`,
      facility_id: b.facility_id,
      medicine_id: b.medicine_id,
      event_date: b.expiry_date!,
    });
  }
  for (const q of quarBatches.slice(0, 4)) {
    alerts.push({
      id: `quarantine-${q.id}`,
      kind: "quarantined_batch",
      severity: "Medium",
      title: `${medById[q.medicine_id]?.name ?? q.medicine_id} batch quarantined`,
      detail: `${q.quantity_on_hand} units held in ${q.batch_number}`,
      facility_id: q.facility_id,
      medicine_id: q.medicine_id,
      event_date: q.quarantined_at ?? q.received_date,
    });
  }

  return {
    snapshot_date: ref,
    reference_date: ref,
    is_populated: true,
    kpis: {
      total_medicines: meds.length,
      total_categories: categoryCoverage.length,
      total_facilities: facs.length,
      total_physical_units: totalPhys,
      total_usable_units: totalUsable,
      total_reserved_units: totalReserved,
      total_quarantined_units: totalQuar,
      usable_stock_pct: usablePct,
      at_risk_medicines: critical + high,
      critical_medicines: critical,
      near_expiry_batches: nearExpiry.length,
      quarantined_batches: quarBatches.length,
      open_stockout_events: openEvents.length,
      open_purchase_orders: openPos.length,
      in_transit_transfers: inTransitCount,
    },
    risk_distribution: { critical, high, medium, low, unavailable },
    category_coverage: categoryCoverage,
    alerts,
    recent_activity: [...store.activityLogs].sort((a, b) => b.id - a.id).slice(0, 10),
  };
}

function getForecast(params: {
  medicine_id?: string | null;
  facility_id?: string | null;
  history_days?: number;
  horizon_days?: number;
}): ForecastResponse {
  const ref = store.referenceDate;
  const histDays = Math.min(90, Math.max(7, params.history_days ?? 30));
  const horizonDays = Math.min(90, Math.max(1, params.horizon_days ?? 7));
  const med = params.medicine_id ? store.medicines.find((m) => m.id === params.medicine_id) : undefined;
  const fac = params.facility_id ? store.facilities.find((f) => f.id === params.facility_id) : undefined;
  const histStart = addDaysIso(ref, -(histDays - 1));
  const baseStart = addDaysIso(ref, -(TRAILING_WINDOW_DAYS - 1));

  const filtered = store.consumption.filter(
    (r) =>
      (!params.medicine_id || r.medicine_id === params.medicine_id) &&
      (!params.facility_id || r.facility_id === params.facility_id),
  );
  const assessed = assessDemoEligibility(filtered, addDaysIso(ref, -(Math.max(histDays, TRAILING_WINDOW_DAYS) - 1)), ref);
  const facTypeById = Object.fromEntries(store.facilities.map((f) => [f.id, f.facility_type]));

  const byDay = new Map<
    string,
    { dispensed: number; closing: number; usable: number; receipts: number; tIn: number; tOut: number; losses: number; inelig: number }
  >();
  const seriesElig = new Map<string, number[]>();
  const histRawByDay = new Map<string, number>();
  const histEligByDay = new Map<string, number>();
  const weekdayTotals: number[][] = [[], [], [], [], [], [], []];
  const eligDayTotals = new Map<string, number>();
  let excludedDays = 0;
  let excludedStockout = 0;
  let excludedRecovery = 0;

  for (const { point: r, eligible, reason } of assessed) {
    if (facTypeById[r.facility_id] !== "phc") continue;
    if (r.date >= histStart) {
      histRawByDay.set(r.date, (histRawByDay.get(r.date) ?? 0) + r.units_dispensed);
      if (eligible) histEligByDay.set(r.date, (histEligByDay.get(r.date) ?? 0) + r.units_dispensed);
      const cur = byDay.get(r.date) ?? { dispensed: 0, closing: 0, usable: 0, receipts: 0, tIn: 0, tOut: 0, losses: 0, inelig: 0 };
      cur.dispensed += r.units_dispensed;
      cur.closing += r.closing_stock;
      cur.usable += r.usable_closing_stock;
      cur.receipts += r.receipts;
      cur.tIn += r.transfers_in;
      cur.tOut += r.transfers_out;
      cur.losses += r.adjustment_losses;
      if (!eligible) cur.inelig += 1;
      byDay.set(r.date, cur);
    }
    if (r.date >= baseStart) {
      if (eligible) {
        const k = `${r.facility_id}:${r.medicine_id}`;
        const arr = seriesElig.get(k) ?? [];
        arr.push(r.units_dispensed);
        seriesElig.set(k, arr);
        eligDayTotals.set(r.date, (eligDayTotals.get(r.date) ?? 0) + r.units_dispensed);
      } else {
        excludedDays += 1;
        if (reason === "zero_usable_closing_stock" || reason === "stockout_event_overlap") excludedStockout += 1;
        else if (reason === "post_stockout_recovery_boundary") excludedRecovery += 1;
      }
    }
  }

  let baselineDaily = 0;
  let validSeriesCount = 0;
  for (const vals of seriesElig.values()) {
    if (vals.length >= MIN_ELIGIBLE_OBS) {
      validSeriesCount += 1;
      const mu = vals.reduce((a, b) => a + b, 0) / vals.length;
      baselineDaily += mu;
    }
  }
  const hasBaseline = validSeriesCount > 0;
  baselineDaily = Number(baselineDaily.toFixed(2));

  for (const [d, tot] of eligDayTotals.entries()) {
    const wd = new Date(`${d}T00:00:00Z`).getUTCDay();
    if (baselineDaily > 0) weekdayTotals[wd].push(tot / baselineDaily);
  }
  const weekdayMult = weekdayTotals.map((arr) =>
    arr.length >= 2 ? Math.max(0.75, Math.min(1.25, arr.reduce((a, b) => a + b, 0) / arr.length)) : 1,
  );
  const dayVals = Array.from(eligDayTotals.values());
  const std =
    dayVals.length >= 7
      ? Math.sqrt(
          dayVals.reduce((s, v) => {
            const m = dayVals.reduce((a, b) => a + b, 0) / dayVals.length;
            return s + (v - m) ** 2;
          }, 0) /
            (dayVals.length - 1),
        )
      : null;

  const forecastSeries: ForecastPoint[] = [];
  let projTotal = 0;
  let loTotal = 0;
  let hiTotal = 0;
  if (hasBaseline) {
    for (let i = 1; i <= horizonDays; i++) {
      const target = addDaysIso(ref, i);
      const wd = new Date(`${target}T00:00:00Z`).getUTCDay();
      const pred = Number((baselineDaily * weekdayMult[wd]).toFixed(1));
      projTotal += pred;
      const margin = std !== null ? 1.28 * std : null;
      const lo = margin !== null ? Number(Math.max(0, pred - margin).toFixed(1)) : null;
      const hi = margin !== null ? Number((pred + margin).toFixed(1)) : null;
      if (lo !== null) loTotal += lo;
      if (hi !== null) hiTotal += hi;
      forecastSeries.push({ date: target, predicted_units: pred, lower_bound: lo, upper_bound: hi });
    }
  }

  const rawMean = histRawByDay.size ? Number((Array.from(histRawByDay.values()).reduce((a, b) => a + b, 0) / histRawByDay.size).toFixed(1)) : null;
  const eligMean = histEligByDay.size ? Number((Array.from(histEligByDay.values()).reduce((a, b) => a + b, 0) / histEligByDay.size).toFixed(1)) : null;

  const limitations = [
    "Demo Mode operational baseline estimate only (not an AI/ML prediction): trailing 28-day censoring-filtered PHC mean projected over the selected horizon.",
    "Observation eligibility uses conservative operational heuristics (PHC clinic, usable_closing_stock > 0, no overlapping StockoutEvent, and non-depleted prior day).",
    "Accuracy is NOT evaluated operationally (accuracy_evaluated=false) because simulated holdout truth remains isolated.",
  ];
  if (rawMean !== null && eligMean !== null && hasBaseline) {
    const deltaPct = eligMean > 0 ? (((baselineDaily - eligMean) / eligMean) * 100).toFixed(1) : "0.0";
    limitations.push(
      `Historical comparison (${histDays}d window): unadjusted raw mean was ${rawMean} units/day vs. ${eligMean} units/day across eligible days (${Number(deltaPct) > 0 ? "+" : ""}${deltaPct}% vs. 28d baseline ${baselineDaily}/day).`,
    );
  }

  return {
    medicine_id: params.medicine_id ?? null,
    medicine_name: med?.name ?? "All Essential Medicines (Network)",
    facility_id: params.facility_id ?? null,
    facility_name: fac?.name ?? "All PHCs (Network Dispensing)",
    methodology: "operational_baseline_estimate",
    status: hasBaseline ? "baseline_ready" : "insufficient_evidence",
    accuracy_evaluated: false,
    latest_daily_date: ref,
    requested_reference_date: ref,
    current_calendar_date: ref,
    data_staleness_days: 0,
    is_stale_snapshot: false,
    stale_warning: null,
    history_days: histDays,
    horizon_days: horizonDays,
    forecast_window_start: addDaysIso(ref, 1),
    forecast_window_end: addDaysIso(ref, horizonDays),
    eligible_observation_days: eligDayTotals.size,
    excluded_observation_days: excludedDays,
    excluded_stockout_days: excludedStockout,
    excluded_recovery_days: excludedRecovery,
    baseline_daily_rate: hasBaseline ? baselineDaily : null,
    projected_total: hasBaseline ? Number(projTotal.toFixed(1)) : null,
    uncertainty_lower_total: hasBaseline && std !== null ? Number(loTotal.toFixed(1)) : null,
    uncertainty_upper_total: hasBaseline && std !== null ? Number(hiTotal.toFixed(1)) : null,
    residual_censoring_note: limitations[1],
    limitations,
    historical_series: Array.from(byDay.entries())
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([d, v]) => ({
        date: d,
        facility_id: params.facility_id ?? "network-phc",
        medicine_id: params.medicine_id ?? "all",
        units_dispensed: v.dispensed,
        closing_stock: v.closing,
        usable_closing_stock: v.usable,
        receipts: v.receipts,
        transfers_in: v.tIn,
        transfers_out: v.tOut,
        adjustment_losses: v.losses,
        is_eligible_baseline_obs: v.inelig === 0,
        exclusion_reason: v.inelig > 0 ? "partial_scope_censored" : null,
      })),
    forecast_series: forecastSeries,
  };
}

function getStockouts(params?: {
  facility_id?: string | null;
  medicine_id?: string | null;
  risk_tier?: RiskTier | null;
}): StockoutIntelligenceResponse {
  const ref = store.referenceDate;
  const rates = computeTrailingRates();
  const supById = Object.fromEntries(store.suppliers.map((s) => [s.id, s]));
  const riskSort: Record<string, number> = { Critical: 0, High: 1, Medium: 2, Low: 3, None: 4 };

  const watchlist: StockoutWatchlistItem[] = [];
  for (const fac of store.facilities) {
    if (fac.facility_type !== "phc") continue;
    if (params?.facility_id && fac.id !== params.facility_id) continue;
    for (const med of store.medicines) {
      if (params?.medicine_id && med.id !== params.medicine_id) continue;
      const usable = store.batches
        .filter((b) => b.facility_id === fac.id && b.medicine_id === med.id)
        .reduce((s, b) => s + batchUsableQty(b, ref), 0);
      const pendingIn = store.transfers
        .filter(
          (t) =>
            t.target_facility_id === fac.id &&
            t.medicine_id === med.id &&
            (t.status === "authorised" || t.status === "in_transit"),
        )
        .reduce((s, t) => s + t.quantity, 0);
      const facPo = store.purchaseOrders
        .filter((po) => po.facility_id === fac.id && po.medicine_id === med.id)
        .reduce((s, po) => s + outstandingPoUnits(po), 0);
      const delayedPos = store.purchaseOrders
        .filter((po) => po.medicine_id === med.id && po.status === "delayed")
        .map((po) => po.order_number);
      const leadDays = supById[med.preferred_supplier_id].expected_lead_time_days;
      const rInfo = rates.get(`${fac.id}:${med.id}`);
      const rateRaw = rInfo?.rate ?? null;
      const rate = rateRaw !== null ? Number(rateRaw.toFixed(2)) : null;
      const cov = rateRaw !== null && rateRaw > 0 ? Number((usable / rateRaw).toFixed(1)) : null;
      const effCov = rateRaw !== null && rateRaw > 0 ? Number(((usable + pendingIn + facPo) / rateRaw).toFixed(1)) : null;
      const openEv = store.stockoutEvents.find(
        (e) => e.facility_id === fac.id && e.medicine_id === med.id && e.end_date === null,
      );
      const tier = deriveRiskTier({
        usable,
        coverage: cov,
        safetyBuffer: med.safety_buffer_days,
        targetCoverage: med.target_coverage_days,
        hasOpenStockout: Boolean(openEv),
        effectiveCoverage: effCov,
        incomingUnits: pendingIn + facPo,
        leadTimeDays: leadDays,
      });
      if (params?.risk_tier && tier !== params.risk_tier) continue;

      const ctx = `${usable} usable, +${pendingIn} transfer, +${facPo} PO units, supplier lead time ${leadDays}d.`;
      const delayStr = delayedPos.length ? ` Delayed upstream PO(s): ${delayedPos.join(", ")}.` : "";
      const explanation = openEv
        ? `Open stockout event since ${openEv.start_date} (${openEv.cause}); ${ctx}${delayStr}`
        : tier === "Critical"
          ? `On-hand coverage (${cov}d) is below ${med.safety_buffer_days}d safety buffer without full confirmed arrivals (${effCov}d effective); ${ctx}${delayStr}`
          : tier === "High"
            ? `On-hand coverage (${cov}d) sits within high-watch band vs. ${med.safety_buffer_days}d buffer / ${leadDays}d lead time; ${ctx}${delayStr}`
            : tier === "Medium"
              ? `On-hand coverage (${cov}d) is below ${med.target_coverage_days}d target; ${ctx}`
              : tier === "Low"
                ? `On-hand coverage (${cov}d) meets or exceeds ${med.target_coverage_days}d target; ${ctx}`
                : `Insufficient baseline observations (${rInfo?.obsDays ?? 0}d); ${ctx}`;

      watchlist.push({
        facility_id: fac.id,
        facility_code: fac.code,
        facility_name: fac.name,
        medicine_id: med.id,
        medicine_name: med.name,
        category: med.category,
        usable_stock: usable,
        pending_in_units: pendingIn + facPo,
        trailing_daily_use: rate,
        eligible_observation_days: rInfo?.obsDays ?? 0,
        days_of_stock: cov,
        depletion_estimate_date: cov !== null ? addDaysIso(ref, Math.floor(cov)) : null,
        safety_buffer_days: med.safety_buffer_days,
        risk_tier: tier,
        has_open_stockout: Boolean(openEv),
        explanation,
        recommended_action:
          tier === "Critical"
            ? "Prioritize depot transfer or emergency PO."
            : tier === "High"
              ? "Queue replenishment draft in next cycle."
              : "Monitor consumption and pipeline arrivals.",
      });
    }
  }

  watchlist.sort((a, b) => (riskSort[a.risk_tier ?? "None"] - riskSort[b.risk_tier ?? "None"]) || (a.days_of_stock ?? 9999) - (b.days_of_stock ?? 9999));

  const facById = Object.fromEntries(store.facilities.map((f) => [f.id, f]));
  const medById = Object.fromEntries(store.medicines.map((m) => [m.id, m]));
  const events: StockoutEventItem[] = store.stockoutEvents
    .filter((e) => (!params?.facility_id || e.facility_id === params.facility_id) && (!params?.medicine_id || e.medicine_id === params.medicine_id))
    .map((e) => ({
      id: e.id,
      facility_id: e.facility_id,
      facility_code: facById[e.facility_id].code,
      facility_name: facById[e.facility_id].name,
      medicine_id: e.medicine_id,
      medicine_name: medById[e.medicine_id].name,
      start_date: e.start_date,
      end_date: e.end_date,
      stockout_days: e.stockout_days,
      estimated_unmet_units: e.estimated_unmet_units,
      cause: e.cause,
      notes: e.notes,
      is_open: e.end_date === null,
      created_at: `${e.start_date}T09:00:00Z`,
    }));

  return {
    reference_date: ref,
    watchlist_total: watchlist.length,
    watchlist,
    events_total: events.length,
    limit: 50,
    offset: 0,
    events,
  };
}

function getExpiry(params?: {
  window_days?: number | null;
  facility_id?: string | null;
  medicine_id?: string | null;
}): ExpiryIntelligenceResponse {
  const ref = store.referenceDate;
  const relevant = [...store.batches]
    .filter((b) => b.received_date <= ref && b.status !== "depleted" && (b.quantity_on_hand > 0 || b.status === "expired"))
    .sort(
      (a, b) =>
        (batchUsableQty(a, ref) > 0 ? 0 : 1) - (batchUsableQty(b, ref) > 0 ? 0 : 1) ||
        (a.expiry_date ?? "9999").localeCompare(b.expiry_date ?? "9999") ||
        batchUsableQty(b, ref) - batchUsableQty(a, ref) ||
        a.id - b.id,
    );

  let expCount = 0;
  let e30Count = 0;
  let e60Count = 0;
  let e90Count = 0;
  let quarCount = 0;
  let revCount = 0;
  const facBuckets = new Map<string, ExpirySummaryBucket>();
  const medBuckets = new Map<string, ExpirySummaryBucket>();
  const facById = Object.fromEntries(store.facilities.map((f) => [f.id, f]));
  const medById = Object.fromEntries(store.medicines.map((m) => [m.id, m]));
  const items: ExpiryBatchItem[] = [];

  relevant.forEach((b, idx) => {
    const [cohort, daysLeft] = classifyBatch(b, ref);
    if (cohort === "expired") expCount += 1;
    else if (cohort === "expiring_30d") e30Count += 1;
    else if (cohort === "expiring_60d") e60Count += 1;
    else if (cohort === "expiring_90d") e90Count += 1;
    else if (cohort === "quarantined") quarCount += 1;
    if (b.reviewed_at) revCount += 1;

    const fb = facBuckets.get(b.facility_id) ?? {
      key_id: b.facility_id,
      label: facById[b.facility_id].name,
      expired_units: 0,
      expiring_30d_units: 0,
      expiring_60d_units: 0,
      quarantined_units: 0,
      reviewed_batches: 0,
      unreviewed_at_risk_batches: 0,
    };
    const mb = medBuckets.get(b.medicine_id) ?? {
      key_id: b.medicine_id,
      label: medById[b.medicine_id].name,
      expired_units: 0,
      expiring_30d_units: 0,
      expiring_60d_units: 0,
      quarantined_units: 0,
      reviewed_batches: 0,
      unreviewed_at_risk_batches: 0,
    };
    for (const bucket of [fb, mb]) {
      if (cohort === "expired") bucket.expired_units += b.quantity_on_hand;
      else if (cohort === "expiring_30d") bucket.expiring_30d_units += b.quantity_on_hand;
      else if (cohort === "expiring_60d") bucket.expiring_60d_units += b.quantity_on_hand;
      else if (cohort === "quarantined") bucket.quarantined_units += b.quantity_on_hand;
      if (b.reviewed_at) bucket.reviewed_batches += 1;
      else if (cohort === "expired" || cohort === "expiring_30d" || cohort === "expiring_60d" || cohort === "quarantined") {
        bucket.unreviewed_at_risk_batches += 1;
      }
    }
    facBuckets.set(b.facility_id, fb);
    medBuckets.set(b.medicine_id, mb);

    if (params?.facility_id && b.facility_id !== params.facility_id) return;
    if (params?.medicine_id && b.medicine_id !== params.medicine_id) return;
    if (
      params?.window_days !== undefined &&
      params.window_days !== null &&
      cohort !== "quarantined" &&
      cohort !== "expired" &&
      cohort !== "missing_expiry"
    ) {
      if (daysLeft === null || daysLeft > params.window_days) return;
    }

    items.push({
      ...toBatchItem(b),
      cohort,
      fefo_priority_rank: idx + 1,
    });
  });

  return {
    reference_date: ref,
    window_days: params?.window_days ?? null,
    expired_batches_count: expCount,
    expiring_30d_count: e30Count,
    expiring_60d_count: e60Count,
    expiring_90d_count: e90Count,
    quarantined_count: quarCount,
    reviewed_count: revCount,
    by_facility: Array.from(facBuckets.values()),
    by_medicine: Array.from(medBuckets.values()),
    total: items.length,
    limit: 100,
    offset: 0,
    items,
  };
}

function getProcurementRecommendations(): ProcurementRecommendationsResponse {
  const ref = store.referenceDate;
  const rates = computeTrailingRates();
  const supById = Object.fromEntries(store.suppliers.map((s) => [s.id, s]));

  const depotRemainingByLot = new Map<number, number>();
  for (const b of store.batches) {
    if (b.facility_id === DEPOT_ID && isBatchUsableOn(b, ref)) {
      depotRemainingByLot.set(b.id, Math.max(0, b.quantity_on_hand - b.quantity_reserved));
    }
  }
  for (const d of store.drafts) {
    if (d.status !== "draft" || d.action_type !== "redistribution" || d.source_facility_id !== DEPOT_ID) continue;
    let rem = d.draft_units;
    for (const b of store.batches.filter((x) => x.facility_id === DEPOT_ID && x.medicine_id === d.medicine_id && isBatchUsableOn(x, ref))) {
      const take = Math.min(rem, depotRemainingByLot.get(b.id) ?? 0);
      depotRemainingByLot.set(b.id, (depotRemainingByLot.get(b.id) ?? 0) - take);
      rem -= take;
      if (rem <= 0) break;
    }
  }

  type Cand = { cov: number; fac: DemoFacilitySeed; med: DemoMedicineSeed; usable: number; inTr: number; inPo: number; rate: number };
  const cands: Cand[] = [];
  for (const fac of store.facilities) {
    if (fac.facility_type !== "phc") continue;
    for (const med of store.medicines) {
      const rate = rates.get(`${fac.id}:${med.id}`)?.rate ?? null;
      if (!rate || rate <= 0) continue;
      const usable = store.batches
        .filter((b) => b.facility_id === fac.id && b.medicine_id === med.id)
        .reduce((s, b) => s + batchUsableQty(b, ref), 0);
      const inTr = store.transfers
        .filter((t) => t.target_facility_id === fac.id && t.medicine_id === med.id && (t.status === "authorised" || t.status === "in_transit"))
        .reduce((s, t) => s + t.quantity, 0);
      const inPo = store.purchaseOrders
        .filter((po) => po.facility_id === fac.id && po.medicine_id === med.id)
        .reduce((s, po) => s + outstandingPoUnits(po), 0);
      const cov = (usable + inTr + inPo) / rate;
      if (cov < med.safety_buffer_days) cands.push({ cov, fac, med, usable, inTr, inPo, rate });
    }
  }
  cands.sort((a, b) => a.cov - b.cov || a.fac.id.localeCompare(b.fac.id) || a.med.id.localeCompare(b.med.id));

  const items: ProcurementRecommendationItem[] = [];
  for (const c of cands) {
    const transit = TRANSIT_DAYS[c.fac.id] ?? 1;
    const netPos = c.usable + c.inTr + c.inPo;
    const sup = supById[c.med.preferred_supplier_id];
    const minExp = addDaysIso(ref, transit + SAFETY_MARGIN_DAYS);
    const eligibleLots = store.batches
      .filter((b) => b.facility_id === DEPOT_ID && b.medicine_id === c.med.id && b.expiry_date && b.expiry_date > minExp && (depotRemainingByLot.get(b.id) ?? 0) > 0)
      .sort((a, b) => a.expiry_date!.localeCompare(b.expiry_date!) || a.id - b.id);
    const depotAvail = eligibleLots.reduce((s, b) => s + (depotRemainingByLot.get(b.id) ?? 0), 0);
    const qRed = Math.max(0, Math.ceil(c.rate * (c.med.target_coverage_days + transit)) - netPos);
    const qPo = Math.max(0, Math.ceil(c.rate * (c.med.target_coverage_days + sup.expected_lead_time_days + transit)) - netPos);
    const existing = store.drafts.find((d) => d.status === "draft" && d.facility_id === c.fac.id && d.medicine_id === c.med.id);

    let actionType: ActionType;
    let srcFac: string | null = null;
    let recUnits: number;
    let reason: string;
    if (qRed > 0 && depotAvail >= qRed) {
      actionType = "redistribution";
      srcFac = DEPOT_ID;
      recUnits = qRed;
      let rem = recUnits;
      for (const b of eligibleLots) {
        const take = Math.min(rem, depotRemainingByLot.get(b.id) ?? 0);
        depotRemainingByLot.set(b.id, (depotRemainingByLot.get(b.id) ?? 0) - take);
        rem -= take;
        if (rem <= 0) break;
      }
      reason = `Net position (${netPos}; ${c.cov.toFixed(1)}d) < ${c.med.safety_buffer_days}d buffer; unallocated depot stock (${depotAvail} units) covers replenishment.`;
    } else if (qPo > 0) {
      actionType = "purchase";
      recUnits = qPo;
      reason = `Net position (${netPos}; ${c.cov.toFixed(1)}d) < ${c.med.safety_buffer_days}d buffer and remaining depot stock (${depotAvail}) < ${qRed}; supplier PO via ${sup.name} (${sup.expected_lead_time_days}d lead).`;
    } else {
      continue;
    }

    items.push({
      facility_id: c.fac.id,
      facility_code: c.fac.code,
      facility_name: c.fac.name,
      medicine_id: c.med.id,
      medicine_name: c.med.name,
      category: c.med.category,
      supplier_id: sup.id,
      supplier_name: sup.name,
      expected_lead_time_days: sup.expected_lead_time_days,
      action_type: actionType,
      source_facility_id: srcFac,
      usable_stock: c.usable,
      incoming_transfer_units: c.inTr,
      outstanding_po_units: c.inPo,
      net_position: netPos,
      trailing_daily_use: Number(c.rate.toFixed(2)),
      coverage_days: Number(c.cov.toFixed(1)),
      safety_buffer_days: c.med.safety_buffer_days,
      target_coverage_days: c.med.target_coverage_days,
      recommended_units: recUnits,
      depot_available_units: depotAvail,
      explanation: existing ? `Open draft #${existing.id} pending submission. ${reason}` : reason,
      existing_draft_id: existing?.id ?? null,
    });
  }

  return { reference_date: ref, total: items.length, items };
}

function getRedistributionRecommendations(): RedistributionRecommendationsResponse {
  const ref = store.referenceDate;
  const rates = computeTrailingRates();
  const lotRem = new Map<number, number>(store.batches.map((b) => [b.id, batchUsableQty(b, ref)]));
  const recs: RedistributionRecommendationItem[] = [];

  for (const med of store.medicines) {
    const deficits: Array<{ fac: DemoFacilitySeed; usable: number; pend: number; rate: number; cov: number; need: number }> = [];
    for (const fac of store.facilities) {
      if (fac.facility_type !== "phc") continue;
      const rate = rates.get(`${fac.id}:${med.id}`)?.rate ?? null;
      if (!rate || rate <= 0) continue;
      const usable = store.batches.filter((b) => b.facility_id === fac.id && b.medicine_id === med.id).reduce((s, b) => s + batchUsableQty(b, ref), 0);
      const pend = store.transfers
        .filter((t) => t.target_facility_id === fac.id && t.medicine_id === med.id && (t.status === "authorised" || t.status === "in_transit"))
        .reduce((s, t) => s + t.quantity, 0);
      const cov = (usable + pend) / rate;
      if (cov < med.safety_buffer_days) {
        const transit = TRANSIT_DAYS[fac.id] ?? 1;
        const need = Math.max(1, Math.ceil(rate * (med.target_coverage_days + transit)) - usable - pend);
        deficits.push({ fac, usable, pend, rate, cov, need });
      }
    }
    deficits.sort((a, b) => a.cov - b.cov || a.fac.id.localeCompare(b.fac.id));

    const donorSurplus = new Map<string, { usable: number; reserve: number; rem: number }>();
    for (const src of store.facilities) {
      const usable = store.batches.filter((b) => b.facility_id === src.id && b.medicine_id === med.id).reduce((s, b) => s + batchUsableQty(b, ref), 0);
      if (usable <= 0) continue;
      let reserve = 0;
      if (src.facility_type !== "district_depot") {
        const sRate = rates.get(`${src.id}:${med.id}`)?.rate ?? null;
        if (!sRate || sRate <= 0) continue;
        reserve = Math.ceil(sRate * med.target_coverage_days);
      }
      const alreadyRec = store.transfers
        .filter((t) => t.source_facility_id === src.id && t.medicine_id === med.id && t.status === "recommended")
        .reduce((s, t) => s + t.quantity, 0);
      const surplus = usable - reserve - alreadyRec;
      if (surplus > 0) donorSurplus.set(src.id, { usable, reserve, rem: surplus });
    }

    for (const target of deficits) {
      const transit = TRANSIT_DAYS[target.fac.id] ?? 1;
      const minExp = addDaysIso(ref, transit + SAFETY_MARGIN_DAYS);
      let best: { src: DemoFacilitySeed; usable: number; reserve: number; qty: number; lot: DemoBatchRecord; rem: number } | null = null;
      for (const [srcId, dInfo] of donorSurplus.entries()) {
        if (srcId === target.fac.id || dInfo.rem <= 0) continue;
        const srcFac = store.facilities.find((f) => f.id === srcId)!;
        const lot = store.batches
          .filter((b) => b.facility_id === srcId && b.medicine_id === med.id && isBatchUsableOn(b, ref) && b.expiry_date && b.expiry_date > minExp && (lotRem.get(b.id) ?? 0) > 0)
          .sort((a, b) => a.expiry_date!.localeCompare(b.expiry_date!) || a.id - b.id)[0];
        if (!lot) continue;
        const qty = Math.min(dInfo.rem, lotRem.get(lot.id) ?? 0, target.need);
        if (qty <= 0) continue;
        if (
          best === null ||
          (srcFac.facility_type === "district_depot" && best.src.facility_type !== "district_depot") ||
          (srcFac.facility_type === best.src.facility_type && qty > best.qty)
        ) {
          best = { src: srcFac, usable: dInfo.usable, reserve: dInfo.reserve, qty, lot, rem: dInfo.rem };
        }
      }
      if (best) {
        donorSurplus.set(best.src.id, { usable: best.usable, reserve: best.reserve, rem: best.rem - best.qty });
        lotRem.set(best.lot.id, Math.max(0, (lotRem.get(best.lot.id) ?? 0) - best.qty));
        recs.push({
          source_facility_id: best.src.id,
          source_facility_code: best.src.code,
          source_facility_name: best.src.name,
          target_facility_id: target.fac.id,
          target_facility_code: target.fac.code,
          target_facility_name: target.fac.name,
          medicine_id: med.id,
          medicine_name: med.name,
          source_usable_stock: best.usable,
          source_reserved_buffer: best.reserve,
          source_transferable_units: best.rem,
          target_usable_stock: target.usable,
          target_pending_in: target.pend,
          target_trailing_daily_use: Number(target.rate.toFixed(2)),
          target_coverage_days: Number(target.cov.toFixed(1)),
          recommended_units: best.qty,
          eligible_fefo_batch_id: best.lot.id,
          eligible_batch_number: best.lot.batch_number,
          eligible_batch_expiry: best.lot.expiry_date!,
          safety_margin_days: SAFETY_MARGIN_DAYS,
          explanation: `${target.fac.name} is at ${target.cov.toFixed(1)}d coverage. ${best.src.name} has ${best.rem} unallocated safe surplus units on FEFO lot ${best.lot.batch_number}.`,
        });
      }
    }
  }

  return { reference_date: ref, total: recs.length, items: recs };
}

function getReportSummary(kind: ReportKind): ReportSummaryResponse {
  const ref = store.referenceDate;
  if (kind === "inventory_snapshot") {
    const meds = buildMedicineSummaries();
    return {
      kind,
      title: "Operational Inventory Snapshot (Demo Mode)",
      reference_date: ref,
      columns: ["Medicine", "Category", "Physical", "Usable", "Reserved", "Quarantined", "Coverage (d)", "Risk"],
      rows: meds.map((m) => [m.name, m.category, m.physical_stock, m.usable_stock, m.reserved_stock, m.quarantined_stock, m.coverage_days, m.risk_tier]),
      row_count: meds.length,
    };
  }
  if (kind === "demand_summary") {
    const rows = getStockouts().watchlist;
    return {
      kind,
      title: "PHC Demand Baseline Summary (Demo Mode)",
      reference_date: ref,
      columns: ["Facility", "Medicine", "Daily Baseline", "Eligible Days", "Usable", "Coverage (d)"],
      rows: rows.map((r) => [r.facility_code, r.medicine_name, r.trailing_daily_use, r.eligible_observation_days, r.usable_stock, r.days_of_stock]),
      row_count: rows.length,
    };
  }
  if (kind === "stockout_summary") {
    const evs = getStockouts().events;
    return {
      kind,
      title: "Stockout Episode Register (Demo Mode)",
      reference_date: ref,
      columns: ["Facility", "Medicine", "Start", "End", "Days", "Cause", "Est. Unmet"],
      rows: evs.map((e) => [e.facility_code, e.medicine_name, e.start_date, e.end_date ?? "Open", e.stockout_days, e.cause, e.estimated_unmet_units]),
      row_count: evs.length,
    };
  }
  if (kind === "expiry_summary") {
    const ex = getExpiry({});
    return {
      kind,
      title: "FEFO Batch Expiry Register (Demo Mode)",
      reference_date: ref,
      columns: ["FEFO #", "Batch", "Facility", "Medicine", "Usable", "On Hand", "Expiry", "Cohort"],
      rows: ex.items.map((b) => [b.fefo_priority_rank, b.batch_number, b.facility_code, b.medicine_name, b.usable_quantity, b.quantity_on_hand, b.expiry_date, b.cohort]),
      row_count: ex.items.length,
    };
  }
  if (kind === "procurement_draft") {
    const facMap = Object.fromEntries(store.facilities.map((f) => [f.id, f.name]));
    const medMap = Object.fromEntries(store.medicines.map((m) => [m.id, m.name]));
    return {
      kind,
      title: "Procurement Draft Items (Demo Mode)",
      reference_date: ref,
      columns: ["Draft ID", "Facility", "Medicine", "Action", "Recommended", "Draft Units", "Status"],
      rows: store.drafts.map((d) => [d.id, facMap[d.facility_id], medMap[d.medicine_id], d.action_type, d.recommended_units, d.draft_units, d.status]),
      row_count: store.drafts.length,
    };
  }
  if (kind === "redistribution_summary") {
    return {
      kind,
      title: "Inter-Facility Redistribution Transfers (Demo Mode)",
      reference_date: ref,
      columns: ["ID", "From", "To", "Medicine", "Quantity", "Status", "Authorised By"],
      rows: store.transfers.map((t) => [t.id, t.source_facility_id, t.target_facility_id, t.medicine_name, t.quantity, t.status, t.authorised_by]),
      row_count: store.transfers.length,
    };
  }
  return {
    kind,
    title: "Operational Activity Log (Demo Mode)",
    reference_date: ref,
    columns: ["ID", "Type", "Title", "Detail", "Facility", "Timestamp"],
    rows: store.activityLogs.map((a) => [a.id, a.event_type, a.title, a.detail, a.facility_id, a.created_at]),
    row_count: store.activityLogs.length,
  };
}

function sanitizeCsvCell(value: string | number | null): string {
  const s = value === null || value === undefined ? "" : String(value);
  const safe = /^[=+\-@\t\r]/.test(s) ? `'${s}` : s;
  return `"${safe.replace(/"/g, '""')}"`;
}

export const demoEngine = {
  getOverview,
  getSnapshotStatus: (): SnapshotStatusResponse => {
    const ref = store.referenceDate;
    return {
      status: "ready",
      snapshot_date: ref,
      latest_daily_date: ref,
      earliest_daily_date: addDaysIso(ref, -89),
      history_days_present: 90,
      facilities_count: store.facilities.length,
      suppliers_count: store.suppliers.length,
      medicines_count: store.medicines.length,
      active_batches_count: store.batches.filter((b) => b.status === "active" && b.quantity_on_hand > 0).length,
      open_stockout_events_count: store.stockoutEvents.filter((e) => e.end_date === null).length,
      is_populated: true,
    };
  },
  getFacilities,
  getMedicines: (params?: { search?: string | null; risk_tier?: RiskTier | null }): MedicineListResponse => {
    let items = buildMedicineSummaries();
    if (params?.risk_tier) items = items.filter((m) => m.risk_tier === params.risk_tier);
    if (params?.search) {
      const q = params.search.toLowerCase();
      items = items.filter((m) => `${m.name} ${m.id} ${m.category}`.toLowerCase().includes(q));
    }
    return { reference_date: store.referenceDate, total: items.length, items };
  },
  getSuppliers: (): SupplierListResponse => {
    const ref = store.referenceDate;
    return {
      total: store.suppliers.length,
      items: store.suppliers.map((s) => ({
        ...s,
        is_active: true,
        medicine_count: store.medicines.filter((m) => m.preferred_supplier_id === s.id).length,
        created_at: `${addDaysIso(ref, -90)}T00:00:00Z`,
      })),
    };
  },
  getMedicineDetail: (medicineId: string): MedicineDetailResponse => {
    const med = buildMedicineSummaries().find((m) => m.id === medicineId);
    if (!med) throw new Error(`Unknown medicine_id: ${medicineId}`);
    const batches = store.batches
      .filter((b) => b.medicine_id === medicineId && b.status !== "depleted" && b.quantity_on_hand > 0)
      .sort((a, b) => (a.expiry_date ?? "9999").localeCompare(b.expiry_date ?? "9999") || a.id - b.id)
      .map(toBatchItem);
    return { medicine: med, batches };
  },
  getBatches: (params?: { facility_id?: string | null; search?: string | null; limit?: number }): BatchListResponse => {
    const items = store.batches
      .filter((b) => b.status !== "depleted" && (b.quantity_on_hand > 0 || b.status === "expired"))
      .map(toBatchItem)
      .filter((b) => (!params?.facility_id || b.facility_id === params.facility_id) && (!params?.search || `${b.batch_number} ${b.medicine_name} ${b.facility_code}`.toLowerCase().includes(params.search.toLowerCase())))
      .sort((a, b) => (a.expiry_date ?? "9999").localeCompare(b.expiry_date ?? "9999") || a.id - b.id);
    const sliced = items.slice(0, params?.limit ?? 100);
    return { reference_date: store.referenceDate, total: items.length, limit: params?.limit ?? 100, offset: 0, items: sliced };
  },
  getInventoryTransactions: (params?: { facility_id?: string | null; limit?: number }): InventoryTransactionListResponse => {
    const items = store.transactions
      .filter((t) => !params?.facility_id || t.facility_id === params.facility_id)
      .slice(0, params?.limit ?? 20);
    return { total: items.length, limit: params?.limit ?? 20, offset: 0, items };
  },
  receiveStock: (payload: ReceiveStockRequest): ReceiveStockResponse => {
    const ref = store.referenceDate;
    const nowIso = new Date().toISOString();
    const facId = payload.facility_id ?? "depot-01";
    const medId = payload.medicine_id ?? "amx";
    const med = store.medicines.find((m) => m.id === medId)!;
    const fac = store.facilities.find((f) => f.id === facId)!;
    const batch: DemoBatchRecord = {
      id: store.nextBatchId++,
      facility_id: facId,
      medicine_id: medId,
      batch_number: payload.batch_number || `GRN-${ref.replace(/-/g, "").slice(2)}-${store.nextBatchId}`,
      quantity_on_hand: payload.units,
      quantity_reserved: 0,
      expiry_date: payload.expiry_date ?? addDaysIso(ref, 365),
      received_date: payload.received_date ?? ref,
      status: "active",
      quarantined_at: null,
      reviewed_at: null,
    };
    store.batches.push(batch);
    const tx: InventoryTransactionItem = {
      id: store.nextTxId++,
      facility_id: facId,
      medicine_id: medId,
      batch_id: batch.id,
      batch_number: batch.batch_number,
      transaction_type: "receipt",
      quantity: payload.units,
      batch_quantity_before: 0,
      batch_quantity_after: payload.units,
      transaction_date: batch.received_date,
      reference_code: payload.reference_code ?? null,
      notes: payload.notes ?? null,
      recorded_by: payload.recorded_by ?? "Demo Operator",
      created_at: nowIso,
    };
    store.transactions.unshift(tx);
    store.activityLogs.unshift({
      id: store.nextActivityId++,
      event_type: "stock_received",
      title: "Demo stock receipt recorded",
      detail: `+${payload.units} units ${med.name} at ${fac.code} (${batch.batch_number})`,
      facility_id: facId,
      medicine_id: medId,
      created_at: nowIso,
    });
    return { batch: toBatchItem(batch), transaction: tx };
  },
  getForecast,
  getStockouts,
  getExpiry,
  reviewExpiryBatch: (batchId: number, payload: { reviewed_by: string; notes?: string }): ReviewBatchResponse => {
    const b = store.batches.find((x) => x.id === batchId);
    if (!b) throw new Error(`Batch id=${batchId} not found.`);
    const nowIso = new Date().toISOString();
    b.reviewed_at = nowIso;
    const med = store.medicines.find((m) => m.id === b.medicine_id)!;
    store.activityLogs.unshift({
      id: store.nextActivityId++,
      event_type: "batch_reviewed",
      title: "Batch reviewed (Demo)",
      detail: `${b.batch_number} · ${med.name} by ${payload.reviewed_by}${payload.notes ? ` · ${payload.notes}` : ""}`,
      facility_id: b.facility_id,
      medicine_id: b.medicine_id,
      created_at: nowIso,
    });
    const [cohort] = classifyBatch(b, store.referenceDate);
    return {
      batch: { ...toBatchItem(b), cohort, fefo_priority_rank: 1 },
      message: `Batch ${b.batch_number} marked reviewed in Demo Mode; stock quantities unchanged.`,
    };
  },
  getProcurementRecommendations,
  getProcurementDrafts: (status?: DraftStatus | null): ProcurementDraftListResponse => {
    const facMap = Object.fromEntries(store.facilities.map((f) => [f.id, f.name]));
    const medMap = Object.fromEntries(store.medicines.map((m) => [m.id, m.name]));
    const items: ProcurementDraftOut[] = store.drafts
      .filter((d) => !status || d.status === status)
      .map((d) => ({
        ...d,
        facility_name: facMap[d.facility_id],
        medicine_name: medMap[d.medicine_id],
      }));
    return { total: items.length, items };
  },
  createProcurementDraft: (payload: { facility_id: string; medicine_id: string; draft_units?: number; action_type?: ActionType; source_facility_id?: string | null }): ProcurementDraftOut => {
    const existing = store.drafts.find((d) => d.status === "draft" && d.facility_id === payload.facility_id && d.medicine_id === payload.medicine_id);
    if (existing) throw new Error(`An active draft (id=${existing.id}) already exists for ${(payload.facility_id, payload.medicine_id)}.`);
    const rec = getProcurementRecommendations().items.find((r) => r.facility_id === payload.facility_id && r.medicine_id === payload.medicine_id);
    const nowIso = new Date().toISOString();
    const recUnits = rec?.recommended_units ?? payload.draft_units ?? 200;
    const draft: DemoDraftRecord = {
      id: store.nextDraftId++,
      facility_id: payload.facility_id,
      medicine_id: payload.medicine_id,
      source_facility_id: payload.source_facility_id ?? rec?.source_facility_id ?? null,
      action_type: payload.action_type ?? rec?.action_type ?? "purchase",
      recommended_units: recUnits,
      draft_units: payload.draft_units ?? recUnits,
      status: "draft",
      updated_at: nowIso,
    };
    store.drafts.unshift(draft);
    const fac = store.facilities.find((f) => f.id === payload.facility_id)!;
    const med = store.medicines.find((m) => m.id === payload.medicine_id)!;
    store.activityLogs.unshift({
      id: store.nextActivityId++,
      event_type: "draft_created",
      title: "Procurement draft added (Demo)",
      detail: `${draft.draft_units} units · ${med.name} (${fac.code})`,
      facility_id: fac.id,
      medicine_id: med.id,
      created_at: nowIso,
    });
    return { ...draft, facility_name: fac.name, medicine_name: med.name };
  },
  updateProcurementDraft: (draftId: number, draftUnits: number): ProcurementDraftOut => {
    const d = store.drafts.find((x) => x.id === draftId && x.status === "draft");
    if (!d) throw new Error("Draft not editable.");
    d.draft_units = draftUnits;
    d.updated_at = new Date().toISOString();
    const fac = store.facilities.find((f) => f.id === d.facility_id)!;
    const med = store.medicines.find((m) => m.id === d.medicine_id)!;
    return { ...d, facility_name: fac.name, medicine_name: med.name };
  },
  discardProcurementDraft: (draftId: number): ProcurementDraftOut => {
    const d = store.drafts.find((x) => x.id === draftId && x.status === "draft");
    if (!d) throw new Error("Draft cannot be discarded.");
    d.status = "discarded";
    d.updated_at = new Date().toISOString();
    const fac = store.facilities.find((f) => f.id === d.facility_id)!;
    const med = store.medicines.find((m) => m.id === d.medicine_id)!;
    return { ...d, facility_name: fac.name, medicine_name: med.name };
  },
  submitProcurementDrafts: (payload: { draft_ids: number[]; authorised_by: string }): SubmitDraftsResponse => {
    const nowIso = new Date().toISOString();
    const facMap = Object.fromEntries(store.facilities.map((f) => [f.id, f.name]));
    const medMap = Object.fromEntries(store.medicines.map((m) => [m.id, m.name]));
    const updated: ProcurementDraftOut[] = [];
    for (const id of payload.draft_ids) {
      const d = store.drafts.find((x) => x.id === id && x.status === "draft");
      if (!d) continue;
      d.status = "submitted";
      d.updated_at = nowIso;
      updated.push({ ...d, facility_name: facMap[d.facility_id], medicine_name: medMap[d.medicine_id] });
      store.activityLogs.unshift({
        id: store.nextActivityId++,
        event_type: "draft_submitted",
        title: "Procurement draft submitted (Demo)",
        detail: `${d.draft_units} units · ${medMap[d.medicine_id]} approved by ${payload.authorised_by}`,
        facility_id: d.facility_id,
        medicine_id: d.medicine_id,
        created_at: nowIso,
      });
    }
    return { submitted_count: updated.length, authorised_by: payload.authorised_by, items: updated };
  },
  getPurchaseOrders: (params?: { limit?: number }): PurchaseOrderListResponse => ({
    total: store.purchaseOrders.length,
    limit: params?.limit ?? 50,
    offset: 0,
    items: store.purchaseOrders.slice(0, params?.limit ?? 50),
  }),
  getRedistributionRecommendations,
  getTransfers: (params?: { limit?: number }): StockTransferListResponse => ({
    total: store.transfers.length,
    limit: params?.limit ?? 50,
    offset: 0,
    items: store.transfers.slice(0, params?.limit ?? 50),
  }),
  createRecommendedTransfer: (payload: { source_facility_id: string; target_facility_id: string; medicine_id: string; quantity: number; requested_by: string }): StockTransferOut => {
    const med = store.medicines.find((m) => m.id === payload.medicine_id)!;
    const nowIso = new Date().toISOString();
    const tr: StockTransferOut = {
      id: store.nextTransferId++,
      source_facility_id: payload.source_facility_id,
      target_facility_id: payload.target_facility_id,
      medicine_id: payload.medicine_id,
      medicine_name: med.name,
      source_batch_id: null,
      destination_batch_id: null,
      quantity: payload.quantity,
      status: "recommended",
      request_group_id: `REQ-DEMO-${store.nextTransferId}`,
      authorised_by: null,
      requested_at: nowIso,
      authorised_at: null,
      dispatched_at: null,
      completed_at: null,
    };
    store.transfers.unshift(tr);
    store.activityLogs.unshift({
      id: store.nextActivityId++,
      event_type: "transfer_recommended",
      title: "Transfer staged (Demo)",
      detail: `${payload.quantity} units ${med.name} (${payload.source_facility_id} -> ${payload.target_facility_id}) by ${payload.requested_by}`,
      facility_id: payload.target_facility_id,
      medicine_id: payload.medicine_id,
      created_at: nowIso,
    });
    return tr;
  },
  authoriseTransfer: (transferId: number, payload: { authorised_by: string }): StockTransferOut => {
    const tr = store.transfers.find((t) => t.id === transferId && t.status === "recommended");
    if (!tr) throw new Error("Transfer not authorisable.");
    const ref = store.referenceDate;
    const lot = store.batches
      .filter((b) => b.facility_id === tr.source_facility_id && b.medicine_id === tr.medicine_id && batchUsableQty(b, ref) >= tr.quantity)
      .sort((a, b) => (a.expiry_date ?? "9999").localeCompare(b.expiry_date ?? "9999") || a.id - b.id)[0];
    if (!lot) throw new Error("Insufficient eligible donor FEFO stock to authorise transfer.");
    const nowIso = new Date().toISOString();
    lot.quantity_reserved += tr.quantity;
    tr.source_batch_id = lot.id;
    tr.status = "authorised";
    tr.authorised_by = payload.authorised_by;
    tr.authorised_at = nowIso;
    store.activityLogs.unshift({
      id: store.nextActivityId++,
      event_type: "transfer_authorised",
      title: "Transfer authorised (Demo)",
      detail: `${tr.quantity} units ${tr.medicine_name} reserved from ${lot.batch_number} by ${payload.authorised_by}`,
      facility_id: tr.source_facility_id,
      medicine_id: tr.medicine_id,
      created_at: nowIso,
    });
    return tr;
  },
  rejectTransfer: (transferId: number, payload: { authorised_by: string }): StockTransferOut => {
    const tr = store.transfers.find((t) => t.id === transferId && (t.status === "recommended" || t.status === "authorised"));
    if (!tr) throw new Error("Transfer not rejectable.");
    if (tr.status === "authorised" && tr.source_batch_id) {
      const lot = store.batches.find((b) => b.id === tr.source_batch_id);
      if (lot) lot.quantity_reserved = Math.max(0, lot.quantity_reserved - tr.quantity);
    }
    tr.status = "rejected";
    tr.authorised_by = payload.authorised_by;
    return tr;
  },
  getActivityLogs: (params?: { limit?: number }): ActivityLogListResponse => ({
    total: store.activityLogs.length,
    limit: params?.limit ?? 40,
    offset: 0,
    items: [...store.activityLogs].sort((a, b) => b.id - a.id).slice(0, params?.limit ?? 40),
  }),
  getReportSummary,
  buildCsvContent: (kind: ReportKind): string => {
    const summary = getReportSummary(kind);
    return [summary.columns.map(sanitizeCsvCell).join(","), ...summary.rows.map((r) => r.map(sanitizeCsvCell).join(","))].join("\n");
  },
  getSettingsInfo: (): SettingsInfoResponse => ({
    app_name: "Stock Sense Demo Engine",
    app_version: "1.0.0-demo",
    environment: "demo",
    read_only_mode: false,
    snapshot_date: store.referenceDate,
    current_calendar_date: store.referenceDate,
    data_staleness_days: 0,
    history_days: 90,
    dataset_name: "stock_sense_simulated_network",
    dataset_version: "1.0.0",
    transfer_safety_margin_days: SAFETY_MARGIN_DAYS,
    default_safety_buffer_days: 7,
    default_target_coverage_days: 28,
    default_expiry_alert_days: 60,
  }),
};
