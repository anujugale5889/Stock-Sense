import { useCallback, useEffect, useId, useMemo, useState } from "react";
import { api } from "./api/client";
import type {
  ActivityLogOut,
  BatchItem,
  DashboardOverviewResponse,
  ExpiryBatchItem,
  ExpiryIntelligenceResponse,
  FacilityStockSummary,
  ForecastResponse,
  InventoryTransactionItem,
  MedicineNetworkSummary,
  ProcurementDraftOut,
  ProcurementRecommendationItem,
  PurchaseOrderOut,
  RedistributionRecommendationItem,
  ReportKind,
  ReportSummaryResponse,
  SettingsInfoResponse,
  SnapshotStatusResponse,
  StockTransferOut,
  StockoutIntelligenceResponse,
  SupplierSummary,
} from "./api/types";
import type { LiveUpdate } from "./App";
import Chart, { historyWindows, type WindowDays } from "./Chart";
import Icon, { type IconName } from "./Icon";
import { Action, Badge, Count, Empty, PageHeading, PanelTitle } from "./ui";
import { formatDate, formatDateTime, formatNumber, getTimeGreeting, MAX_DISPLAY_NAME_LENGTH, risks, themes } from "./workspace";
import type { Page, Risk, Theme } from "./workspace";

export type PageProps = {
  page: Page;
  selection?: string;
  ready: () => void;
  coreLoading: boolean;
  coreError: string | null;
  demoMode: boolean;
  canUseLiveApi: boolean;
  setDemoMode: (enabled: boolean) => void;
  overview: DashboardOverviewResponse | null;
  snapshotStatus: SnapshotStatusResponse | null;
  facilities: FacilityStockSummary[];
  medicines: MedicineNetworkSummary[];
  suppliers: SupplierSummary[];
  drafts: ProcurementDraftOut[];
  activityLogs: ActivityLogOut[];
  settingsInfo: SettingsInfoResponse | null;
  liveUpdates: LiveUpdate[];
  dataVersion: number;
  read: string[];
  preferences: Record<string, boolean>;
  theme: Theme;
  displayName: string | null;
  updateDisplayName: (raw: string) => string | null;
  freshness: number | null;
  go: (page: Page, selection?: string) => void;
  openMedicine: (id: string) => void;
  addInventory: () => void;
  openExplanation: (forecast?: ForecastResponse | null) => void;
  openActivity: () => void;
  confirm: (title: string, copy: string, run: () => void | Promise<void>) => void;
  addDraftForPair: (facilityId: string, medicineId: string, draftUnits?: number) => Promise<void>;
  editDraft: (draftId: number, units: number) => Promise<void>;
  removeDraft: (draftId: number) => Promise<void>;
  submitDrafts: (draftIds: number[]) => Promise<void>;
  reviewBatch: (batchId: number) => Promise<void>;
  setTheme: (theme: Theme) => void;
  setPreference: (id: string, value: boolean) => void;
  refresh: () => void;
  refreshSilent: () => Promise<void>;
  toast: (text: string) => void;
};

function Orbit() {
  const id = useId();
  return (
    <svg className="orbit-art" viewBox="0 0 514 240" fill="none" aria-hidden="true">
      <defs>
        <radialGradient id={`${id}-halo`}>
          <stop stopColor="var(--accent)" stopOpacity=".29" />
          <stop offset="1" stopColor="var(--accent)" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={`${id}-orbit`}>
          <stop stopColor="var(--accent)" stopOpacity=".1" />
          <stop offset=".52" stopColor="var(--accent-bright)" stopOpacity=".82" />
          <stop offset="1" stopColor="var(--accent)" stopOpacity=".19" />
        </linearGradient>
      </defs>
      <ellipse cx="282" cy="121" rx="210" ry="116" fill={`url(#${id}-halo)`} opacity=".6" />
      <g transform="rotate(-13 280 125)" stroke={`url(#${id}-orbit)`}>
        {[86, 111, 139, 169, 199].map((r, i) => (
          <ellipse
            key={r}
            cx="280"
            cy="125"
            rx={r}
            ry={r * 0.41}
            opacity={0.8 - i * 0.105}
            strokeDasharray={i === 3 ? "3 5" : undefined}
          />
        ))}
        <ellipse cx="280" cy="125" rx="147" ry="49" transform="rotate(72 280 125)" opacity=".53" />
        <ellipse cx="280" cy="125" rx="141" ry="42" transform="rotate(-53 280 125)" opacity=".35" />
        <path d="M111 126h339M280 40v170" opacity=".25" strokeDasharray="4 5" />
      </g>
      <g className="orbit-nodes" fill="var(--accent)">
        <circle cx="122" cy="155" r="3" />
        <circle cx="409" cy="136" r="3" />
        <circle cx="366" cy="64" r="2.6" />
        <circle cx="201" cy="189" r="2.7" />
        <circle cx="450" cy="85" r="2" />
      </g>
      <g className="orbit-core">
        <rect
          x="255"
          y="100"
          width="50"
          height="50"
          rx="13"
          fill="var(--accent)"
          fillOpacity=".16"
          stroke="var(--accent)"
          strokeOpacity=".65"
        />
        <path
          d="M264 125h8l5-10 6 19 5-9h8"
          stroke="var(--accent-bright)"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </g>
    </svg>
  );
}

function ApiErrorPanel({
  error,
  onRetry,
  onDemo,
}: {
  error: string;
  onRetry: () => void;
  onDemo?: () => void;
}) {
  return (
    <section className="panel padded section-gap api-error-panel" role="alert">
      <Empty
        icon="alert"
        title="Operational backend error"
        text={error}
        action={
          <div className="panel-actions">
            <Action primary icon="refresh" onClick={onRetry}>
              Retry request
            </Action>
            {onDemo && (
              <Action icon="sparkles" onClick={onDemo}>
                Switch to Demo Mode
              </Action>
            )}
          </div>
        }
      />
    </section>
  );
}

function Kpi({
  title,
  value,
  detail,
  tag,
  icon,
  tone,
  page,
  go,
}: {
  title: string;
  value: number | string | null;
  detail: string;
  tag: string;
  icon: IconName;
  tone: string;
  page: Page;
  go: PageProps["go"];
}) {
  return (
    <button className={`panel kpi tone-${tone}`} onClick={() => go(page)} data-tilt>
      <span className="kpi-top">
        <span className="glyph">
          <Icon name={icon} size={18} />
        </span>
        <span className="kpi-tag">{tag}</span>
      </span>
      <span className="kpi-label">{title}</span>
      <strong>
        {value === null ? (
          "—"
        ) : typeof value === "number" ? (
          <Count value={value} decimals={value % 1 ? 1 : 0} />
        ) : (
          value
        )}
      </strong>
      <small>{detail}</small>
    </button>
  );
}

function RiskRing({
  riskCounts,
  totalMonitored,
  go,
}: {
  riskCounts: Record<Risk, number>;
  totalMonitored: number | null;
  go: PageProps["go"];
}) {
  const [active, setActive] = useState<number | null>(null);
  const counts = risks.map((r) => riskCounts[r] ?? 0);
  const sum = counts.reduce((a, b) => a + b, 0);
  const denom = Math.max(1, sum);

  return (
    <>
      <div className="risk-ring" aria-label="Stockout risk distribution">
        <svg viewBox="0 0 160 160" aria-hidden="true">
          <circle cx="80" cy="80" r="64" className="ring-track" />
          {sum > 0 && (
            <g className="ring-segments">
              {counts.map((count, i) => {
                if (count <= 0) return null;
                const start = (counts.slice(0, i).reduce((a, b) => a + b, 0) / denom) * 100;
                const length = (count / denom) * 100;
                const gap = Math.min(0.68, length * 0.28);
                return (
                  <circle
                    key={risks[i]}
                    cx="80"
                    cy="80"
                    r="64"
                    pathLength="100"
                    className={`ring-segment tone-${risks[i].toLowerCase()}${active !== null && active !== i ? " dim" : ""}`}
                    strokeDasharray={`${Math.max(0.5, length - gap)} ${100 - Math.max(0.5, length - gap)}`}
                    strokeDashoffset={-start}
                    strokeLinecap="round"
                  />
                );
              })}
            </g>
          )}
        </svg>
        <div className="ring-text">
          <strong>{active === null ? (totalMonitored ?? "—") : counts[active]}</strong>
          <span>
            {active === null
              ? totalMonitored === null
                ? "Risk summary unavailable"
                : "Medicines monitored"
              : `${risks[active]} risk`}
          </span>
        </div>
      </div>
      <div className="risk-legend">
        {risks.map((risk, i) => (
          <button
            key={risk}
            className={`tone-${risk.toLowerCase()}`}
            onFocus={() => setActive(i)}
            onBlur={() => setActive(null)}
            onPointerEnter={() => setActive(i)}
            onPointerLeave={() => setActive(null)}
            onClick={() => go("stockout", risk)}
          >
            <i />
            {risk}
            <b>{counts[i]}</b>
          </button>
        ))}
      </div>
    </>
  );
}

function HistoryControl({
  range,
  setRange,
}: {
  range: WindowDays;
  setRange: (value: WindowDays) => void;
}) {
  return (
    <select
      aria-label="Historical range"
      className="control"
      value={range}
      onChange={(e) => setRange(Number(e.target.value) as WindowDays)}
    >
      {historyWindows.map((days) => (
        <option key={days} value={days}>
          Last {days} days
        </option>
      ))}
    </select>
  );
}

function Stats({ items }: { items: [string, string | number | null, string][] }) {
  return (
    <section className="stats-grid">
      {items.map(([label, value, detail]) => (
        <div className="panel stat" key={label} data-tilt>
          <span>{label}</span>
          <strong>
            {value === null ? "—" : typeof value === "number" ? <Count value={value} /> : value}
          </strong>
          <small>{detail}</small>
        </div>
      ))}
    </section>
  );
}

function MedicineCell({
  id,
  name,
  category,
  open,
}: {
  id: string;
  name: string;
  category: string;
  open: () => void;
}) {
  return (
    <button className="medicine-cell" onClick={open}>
      <span className="glyph">
        <Icon name="box" size={16} />
      </span>
      <span>
        <b>{name}</b>
        <small>
          {category} · {id}
        </small>
      </span>
    </button>
  );
}

export function ActivityList({ items }: { items: ActivityLogOut[] }) {
  if (!items.length) {
    return <p className="muted">No operational activity entries recorded yet.</p>;
  }
  return (
    <div className="activity-list">
      {items.map((a) => (
        <div className="activity" key={a.id}>
          <i />
          <div>
            <b>{a.title}</b>
            <small>{a.detail}</small>
          </div>
          <time>{formatDateTime(a.created_at)}</time>
        </div>
      ))}
    </div>
  );
}

function Overview(p: PageProps) {
  const [range, setRange] = useState<WindowDays>(30);
  const [greeting, setGreeting] = useState<string>(() => getTimeGreeting());
  const [fcData, setFcData] = useState<ForecastResponse | null>(null);
  const [fcLoading, setFcLoading] = useState(true);
  const [fcError, setFcError] = useState<string | null>(null);

  useEffect(() => {
    const syncGreeting = () => setGreeting(getTimeGreeting());
    const timer = window.setInterval(syncGreeting, 60_000);
    return () => window.clearInterval(timer);
  }, []);

  const loadNetworkForecast = useCallback(
    async (signal?: AbortSignal) => {
      setFcLoading(true);
      setFcError(null);
      try {
        const res = await api.getForecast({ history_days: range, horizon_days: 7 }, signal);
        setFcData(res);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setFcError(err instanceof Error ? err.message : "Failed to load network forecast.");
      } finally {
        setFcLoading(false);
      }
    },
    [range],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadNetworkForecast(controller.signal);
    return () => controller.abort();
  }, [loadNetworkForecast, p.dataVersion]);

  const ov = p.overview;
  const ovUnavailable = !ov && Boolean(p.coreError);
  const riskCounts: Record<Risk, number> = ov
    ? {
        Critical: ov.risk_distribution.critical,
        High: ov.risk_distribution.high,
        Medium: ov.risk_distribution.medium,
        Low: ov.risk_distribution.low,
      }
    : { Critical: 0, High: 0, Medium: 0, Low: 0 };

  const categories = useMemo(() => {
    if (ov?.category_coverage.length) {
      return ov.category_coverage.map((c) => ({
        label: c.category,
        pct: c.coverage_vs_target_pct !== null ? Math.min(100, Math.round(c.coverage_vs_target_pct)) : null,
      }));
    }
    return [];
  }, [ov]);

  return (
    <>
      <section className="hero panel" data-tilt>
        <Orbit />
        <div className="hero-copy">
          <span className="eyebrow accent">
            <i /> {p.demoMode ? "SIMULATED SUPPLY NETWORK BRIEF" : "SUPPLY NETWORK BRIEF"}
          </span>
          <h1>
            {greeting}
            {p.displayName ? `, ${p.displayName}` : ""}
            <span>.</span>
          </h1>
          <p>
            {p.demoMode
              ? "Your interactive medicine supply demo across 5 facilities and 6 essential medicines."
              : "Your medicine supply network, live from the operational SQLite ledger."}
            <br className="hero-break" /> Review shortages, expiring batches, and replenishment queues.
          </p>
          <Action primary icon="arrow" onClick={() => p.go("procurement")}>
            Review action plan
          </Action>
        </div>
        <div className="hero-stamp">
          <span>{p.demoMode ? "01 / DEMO SNAPSHOT" : "01 / NETWORK SNAPSHOT"}</span>
          <b>
            {ov
              ? `${formatDate(ov.reference_date).toUpperCase()} ${new Date(`${ov.reference_date}T00:00:00Z`).getUTCFullYear()}`
              : p.coreLoading && !p.coreError
                ? "LOADING..."
                : "UNAVAILABLE"}
          </b>
        </div>
      </section>

      {p.coreError && (
        <ApiErrorPanel
          error={p.coreError}
          onRetry={p.refresh}
          onDemo={!p.demoMode ? () => p.setDemoMode(true) : undefined}
        />
      )}

      <div className="section-heading">
        <div>
          <span className="eyebrow">01 / INVENTORY</span>
          <h2>Network overview</h2>
        </div>
        <span className="context-label">
          <Icon name="clock" size={14} />{" "}
          {ov
            ? `Snapshot ${ov.reference_date}`
            : p.coreLoading && !p.coreError
              ? "Loading snapshot..."
              : "Snapshot unavailable"}
        </span>
      </div>

      <section className="kpi-grid" aria-label="Network overview">
        <Kpi
          title="Catalog medicines"
          value={ov ? ov.kpis.total_medicines : ovUnavailable ? "Unavailable" : "..."}
          detail={
            ov
              ? `${ov.kpis.total_categories} categories across ${ov.kpis.total_facilities} facilities`
              : ovUnavailable
                ? "Data unavailable while backend offline"
                : "Loading operational catalog..."
          }
          tag="Catalog"
          icon="box"
          tone="low"
          page="inventory"
          go={p.go}
        />
        <Kpi
          title="Usable stock units"
          value={ov ? ov.kpis.total_usable_units : ovUnavailable ? "Unavailable" : "..."}
          detail={
            ov
              ? `${ov.kpis.usable_stock_pct ?? "—"}% of ${formatNumber(ov.kpis.total_physical_units)} physical · ${formatNumber(ov.kpis.total_reserved_units)} reserved`
              : ovUnavailable
                ? "Cannot verify stock levels offline"
                : "Loading physical & usable totals..."
          }
          tag="Stock"
          icon="grid"
          tone="low"
          page="inventory"
          go={p.go}
        />
        <Kpi
          title="At-risk medicines"
          value={
            ov
              ? (ov.kpis.at_risk_medicines ?? "Unavailable")
              : ovUnavailable
                ? "Unavailable"
                : "..."
          }
          detail={
            ov
              ? `${ov.kpis.critical_medicines ?? 0} critical · ${ov.kpis.open_stockout_events} open stockouts`
              : ovUnavailable
                ? "Risk assessment unavailable offline"
                : "Loading risk assessment..."
          }
          tag="Attention"
          icon="alert"
          tone={ovUnavailable ? "medium" : "critical"}
          page="stockout"
          go={p.go}
        />
        <Kpi
          title="Near-expiry batches"
          value={ov ? ov.kpis.near_expiry_batches : ovUnavailable ? "Unavailable" : "..."}
          detail={
            ov
              ? `${ov.kpis.quarantined_batches} quarantined · ${ov.kpis.open_purchase_orders} open POs`
              : ovUnavailable
                ? "Batch expiry watch unavailable offline"
                : "Loading batch expiry watch..."
          }
          tag="Monitoring"
          icon="clock"
          tone="medium"
          page="expiry"
          go={p.go}
        />
      </section>

      <section className="analytics-grid">
        <article className="panel chart-panel">
          <PanelTitle
            eyebrow="02 / DEMAND INTELLIGENCE"
            title="Operational consumption & baseline"
            action={<HistoryControl range={range} setRange={setRange} />}
          />
          <div className="chart-summary">
            <strong>
              {fcData?.projected_total !== null && fcData?.projected_total !== undefined ? (
                <Count value={Math.round(fcData.projected_total)} />
              ) : fcLoading ? (
                "..."
              ) : (
                "Unavailable"
              )}
            </strong>
            <span>
              units estimated
              <br />
              over the next 7 days (baseline heuristic)
            </span>
            <button
              className="text-button"
              onClick={() => p.openExplanation(fcData)}
              disabled={!fcData}
            >
              <Icon name="sparkles" size={15} /> Explain baseline
            </button>
          </div>
          {fcData?.stale_warning && <p className="muted forecast-warning">{fcData.stale_warning}</p>}
          <Chart
            historicalSeries={fcData?.historical_series ?? []}
            forecastSeries={fcData?.forecast_series ?? []}
            status={fcData?.status}
            loading={fcLoading}
            error={fcError}
            onRetry={p.coreError ? undefined : () => void loadNetworkForecast()}
          />
        </article>
        <article className="panel risk-panel">
          <PanelTitle eyebrow="03 / NETWORK HEALTH" title="Stockout risk" />
          {ovUnavailable ? (
            <p className="muted" role="status">Risk distribution unavailable while the backend is offline.</p>
          ) : (
            <RiskRing
              riskCounts={riskCounts}
              totalMonitored={ov?.kpis.total_medicines ?? p.medicines.length}
              go={p.go}
            />
          )}
          <button className="text-button panel-link" onClick={() => p.go("stockout")}>
            Explore stockout risks <Icon name="arrow" size={16} />
          </button>
        </article>
      </section>

      <section className="minor-grid">
        <article className="panel padded">
          <PanelTitle eyebrow="AVAILABILITY" title="Usable vs. 28d target" />
          {categories.length ? (
            categories.map((cat) => (
              <div className="meter" key={cat.label}>
                <div>
                  <span>{cat.label}</span>
                  <b>{cat.pct !== null ? `${cat.pct}%` : "Unavailable"}</b>
                </div>
                <div>
                  <i style={{ width: `${cat.pct ?? 0}%` }} />
                </div>
              </div>
            ))
          ) : (
            <p className="muted" role={p.coreError ? "status" : undefined}>
              {p.coreError
                ? "Category coverage unavailable while the backend is offline."
                : "No category coverage metrics available yet."}
            </p>
          )}
        </article>

        <article className="panel padded">
          <PanelTitle
            eyebrow="PRIORITY QUEUE"
            title="Supply alerts"
            action={
              <span className="status-pill">
                {p.liveUpdates.filter((x) => !p.read.includes(x.id)).length} unread
              </span>
            }
          />
          {p.coreError ? (
            <p className="muted" role="status">Supply alerts unavailable until the operational snapshot loads.</p>
          ) : p.liveUpdates.length ? (
            p.liveUpdates.map((x) => (
              <button
                className="list-row"
                key={x.id}
                onClick={() => p.go(x.page, x.selection)}
              >
                <span className={`glyph tone-${x.tone}`}>
                  <Icon name={x.icon} size={17} />
                </span>
                <span>
                  <b>{x.title}</b>
                  <small>{x.description}</small>
                </span>
                <Icon name="chevron" size={15} />
              </button>
            ))
          ) : (
            <p className="muted">No active supply alerts.</p>
          )}
        </article>

        <article className="panel padded">
          <PanelTitle
            eyebrow="AUDIT STREAM"
            title="Recent activity"
            action={
              <button className="text-button" onClick={p.openActivity}>
                View all <Icon name="arrow" size={14} />
              </button>
            }
          />
          {p.coreError ? (
            <p className="muted" role="status">Activity data unavailable until the operational snapshot loads.</p>
          ) : (
            <ActivityList items={p.activityLogs.slice(0, 4)} />
          )}
        </article>
      </section>
    </>
  );
}

function Inventory(p: PageProps) {
  const [query, setQuery] = useState("");
  const [risk, setRisk] = useState<string>("All");
  const [facilityFilter, setFacilityFilter] = useState<string>("All");
  const [sort, setSort] = useState("name");
  const [tab, setTab] = useState<"catalog" | "batches">("catalog");

  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [txs, setTxs] = useState<InventoryTransactionItem[]>([]);
  const [batchLoading, setBatchLoading] = useState(false);
  const [batchError, setBatchError] = useState<string | null>(null);

  const loadBatches = useCallback(
    async (signal?: AbortSignal) => {
      setBatchLoading(true);
      setBatchError(null);
      try {
        const [bRes, tRes] = await Promise.all([
          api.getBatches(
            {
              facility_id: facilityFilter === "All" ? undefined : facilityFilter,
              search: query.trim() || undefined,
              limit: 100,
            },
            signal,
          ),
          api.getInventoryTransactions(
            { facility_id: facilityFilter === "All" ? undefined : facilityFilter, limit: 20 },
            signal,
          ),
        ]);
        setBatches(bRes.items);
        setTxs(tRes.items);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setBatchError(err instanceof Error ? err.message : "Failed to load batch register.");
      } finally {
        setBatchLoading(false);
      }
    },
    [facilityFilter, query],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadBatches(controller.signal);
    return () => controller.abort();
  }, [loadBatches, p.dataVersion]);

  const items = useMemo(() => {
    const text = query.trim().toLowerCase();
    return p.medicines
      .filter((m) => {
        const matchQuery =
          !text ||
          `${m.name} ${m.id} ${m.category} ${m.earliest_expiry_batch ?? ""}`
            .toLowerCase()
            .includes(text);
        const matchRisk = risk === "All" || (m.risk_tier ?? "Unavailable") === risk;
        return matchQuery && matchRisk;
      })
      .sort((a, b) =>
        sort === "stock"
          ? b.usable_stock - a.usable_stock
          : sort === "coverage"
            ? (a.coverage_days ?? 9999) - (b.coverage_days ?? 9999)
            : a.name.localeCompare(b.name),
      );
  }, [p.medicines, query, risk, sort]);

  return (
    <>
      <PageHeading
        eyebrow="MEDICINE INTELLIGENCE"
        title="Inventory & batch ledger"
        subtitle="Inspect usable stock, reservations, FEFO batches, and additive receipt transactions across facilities."
        action={
          <Action primary icon="box" onClick={p.addInventory}>
            Receive stock
          </Action>
        }
      />

      {p.coreError && (
        <ApiErrorPanel
          error={p.coreError}
          onRetry={p.refresh}
          onDemo={!p.demoMode ? () => p.setDemoMode(true) : undefined}
        />
      )}

      <Stats
        items={
          p.overview
            ? [
                ["Medicines", p.medicines.length, p.demoMode ? "Simulated network catalog" : "Across live SQLite catalog"],
                [
                  "Usable units",
                  p.medicines.reduce((n, m) => n + m.usable_stock, 0),
                  "Excludes expired & quarantined",
                ],
                [
                  "Reserved units",
                  p.medicines.reduce((n, m) => n + m.reserved_stock, 0),
                  "Allocated to open transfers",
                ],
                [
                  "Active batches",
                  p.medicines.reduce((n, m) => n + m.active_batch_count, 0),
                  `${p.overview.kpis.total_quarantined_units} quarantined units`,
                ],
              ]
            : [
                ["Medicines", p.coreError ? "Unavailable" : "...", "Catalog status"],
                ["Usable units", p.coreError ? "Unavailable" : "...", "Awaiting stock verification"],
                ["Reserved units", p.coreError ? "Unavailable" : "...", "Awaiting transfer ledger"],
                ["Active batches", p.coreError ? "Unavailable" : "...", "Awaiting batch register"],
              ]
        }
      />

      <section className="panel padded">
        <PanelTitle
          eyebrow="STOCK REGISTER"
          title={tab === "catalog" ? "Medicine catalog" : "FEFO batch & ledger register"}
          action={
            <div className="panel-actions">
              <Action
                onClick={() => setTab(tab === "catalog" ? "batches" : "catalog")}
              >
                {tab === "catalog" ? "View batches & ledger" : "View catalog summary"}
              </Action>
              <button
                type="button"
                className="button secondary"
                onClick={async () => {
                  try {
                    await api.downloadReportCsv(
                      "inventory_snapshot",
                      "stock-sense-inventory-snapshot.csv",
                    );
                    p.toast("Downloading inventory snapshot CSV");
                  } catch (error) {
                    p.toast(error instanceof Error ? error.message : "CSV export failed.");
                  }
                }}
              >
                Export CSV <Icon name="download" size={16} />
              </button>
            </div>
          }
        />

        <div className="table-tools">
          <label className="field-search">
            <Icon name="search" size={16} />
            <input
              aria-label="Find medicine or batch"
              placeholder="Find medicine, ID, or batch..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          <select
            aria-label="Filter by facility"
            className="control"
            value={facilityFilter}
            onChange={(e) => setFacilityFilter(e.target.value)}
          >
            <option value="All">All facilities</option>
            {p.facilities.map((f) => (
              <option key={f.id} value={f.id}>
                {f.code} · {f.name}
              </option>
            ))}
          </select>
          {tab === "catalog" && (
            <>
              <select
                aria-label="Filter by risk"
                className="control"
                value={risk}
                onChange={(e) => setRisk(e.target.value)}
              >
                <option value="All">All risk tiers</option>
                {risks.map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </select>
              <select
                aria-label="Sort medicines"
                className="control"
                value={sort}
                onChange={(e) => setSort(e.target.value)}
              >
                <option value="name">Name: A-Z</option>
                <option value="stock">Usable stock: high-low</option>
                <option value="coverage">Coverage: low-high</option>
              </select>
            </>
          )}
        </div>

        {tab === "catalog" ? (
          p.coreError ? (
            <p className="muted" role="status">Medicine catalog unavailable. Retry the request to load verified inventory.</p>
          ) : p.coreLoading ? (
            <p className="muted" role="status">Loading verified medicine catalog...</p>
          ) : items.length ? (
            <div className="table-scroll" tabIndex={0} role="region" aria-label="Medicine catalog table">
              <table>
                <thead>
                  <tr>
                    <th>Medicine</th>
                    <th>Usable ({facilityFilter === "All" ? "Network" : facilityFilter})</th>
                    <th>Reserved</th>
                    <th>Daily use</th>
                    <th>Coverage</th>
                    <th>Risk</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((m) => {
                    const pos =
                      facilityFilter === "All"
                        ? null
                        : m.facility_positions.find((fp) => fp.facility_id === facilityFilter);
                    const usable = pos ? pos.usable_stock : m.usable_stock;
                    const reserved = pos ? pos.reserved_stock : m.reserved_stock;
                    const daily = pos ? pos.trailing_daily_use : m.trailing_daily_use;
                    const cov = pos ? pos.coverage_days : m.coverage_days;

                    return (
                      <tr key={m.id}>
                        <td>
                          <MedicineCell
                            id={m.id}
                            name={m.name}
                            category={m.category}
                            open={() => p.openMedicine(m.id)}
                          />
                        </td>
                        <td>{formatNumber(usable)}</td>
                        <td>{formatNumber(reserved)}</td>
                        <td>{daily !== null ? `${daily} / day` : "Insufficient obs"}</td>
                        <td>{cov !== null ? `${cov} days` : "Unavailable"}</td>
                        <td>
                          <Badge tone={m.risk_tier ?? "Low"}>
                            {m.risk_tier ?? "Unavailable"}
                          </Badge>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty
              title="No matching medicines"
              text="Try another search query, facility, or risk tier."
              action={
                <Action
                  onClick={() => {
                    setQuery("");
                    setRisk("All");
                    setFacilityFilter("All");
                  }}
                >
                  Reset filters
                </Action>
              }
            />
          )
        ) : batchLoading ? (
          <p className="muted">Loading FEFO batch register...</p>
        ) : batchError ? (
          <ApiErrorPanel error={batchError} onRetry={() => void loadBatches()} />
        ) : batches.length ? (
          <>
            <div className="table-scroll" tabIndex={0} role="region" aria-label="FEFO batch table">
              <table>
                <thead>
                  <tr>
                    <th>Batch</th>
                    <th>Medicine</th>
                    <th>Facility</th>
                    <th>Usable / On hand</th>
                    <th>Expiry</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {batches.map((b) => (
                    <tr key={b.id}>
                      <td>
                        <b>{b.batch_number}</b>
                      </td>
                      <td>{b.medicine_name}</td>
                      <td>{b.facility_code}</td>
                      <td>
                        {formatNumber(b.usable_quantity)} / {formatNumber(b.quantity_on_hand)}
                      </td>
                      <td>
                        {b.expiry_date ? `${formatDate(b.expiry_date)} (${b.days_until_expiry}d)` : "None"}
                      </td>
                      <td>
                        <Badge tone={b.status === "quarantined" ? "Critical" : b.status === "expired" ? "High" : "Low"}>
                          {b.status}
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {txs.length > 0 && (
              <div className="ledger-subsection">
                <span className="eyebrow">RECENT LEDGER RECEIPTS ({txs.length})</span>
                <div className="info-list">
                  {txs.slice(0, 5).map((tx) => (
                    <div key={tx.id}>
                      <span>
                        {tx.batch_number} · {tx.facility_id} ({tx.transaction_date})
                      </span>
                      <b>
                        +{formatNumber(tx.quantity)} units ({tx.batch_quantity_before} -&gt;{" "}
                        {tx.batch_quantity_after})
                      </b>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        ) : (
          <Empty title="No batches found" text="Try clearing your facility or text search filter." />
        )}

        <div className="table-foot">
          {tab === "catalog"
            ? `${items.length} of ${p.medicines.length} medicines`
            : `${batches.length} batches shown`}
        </div>
      </section>
    </>
  );
}

function Forecast(p: PageProps) {
  const [medicineId, setMedicineId] = useState<string>(p.selection || "all");
  const [facilityId, setFacilityId] = useState<string>("all");
  const [range, setRange] = useState<WindowDays>(30);
  const [horizonDays, setHorizonDays] = useState<number>(7);

  const [fcData, setFcData] = useState<ForecastResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (p.selection && p.medicines.some((m) => m.id === p.selection)) {
      setMedicineId(p.selection);
    }
  }, [p.selection, p.medicines]);

  const loadForecast = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await api.getForecast(
          {
            medicine_id: medicineId === "all" ? undefined : medicineId,
            facility_id: facilityId === "all" ? undefined : facilityId,
            history_days: range,
            horizon_days: horizonDays,
          },
          signal,
        );
        setFcData(res);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setFcData(null);
        setError(err instanceof Error ? err.message : "Failed to load operational forecast.");
      } finally {
        setLoading(false);
      }
    },
    [medicineId, facilityId, range, horizonDays],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadForecast(controller.signal);
    return () => controller.abort();
  }, [loadForecast, p.dataVersion]);

  const phcFacilities = p.facilities.filter((f) => f.facility_type === "phc");

  return (
    <>
      <PageHeading
        eyebrow="PREDICTIVE SUPPLY"
        title="Demand baseline workbench"
        subtitle="Operational baseline estimates derived from PHC consumption filtered by heuristic stockout exclusions. No holdout accuracy claimed."
        action={
          <Action primary icon="sparkles" disabled={!fcData} onClick={() => p.openExplanation(fcData)}>
            Explain baseline
          </Action>
        }
      />

      {(p.coreError || error) && (
        <ApiErrorPanel
          error={p.coreError ?? error!}
          onRetry={() => (p.coreError ? p.refresh() : void loadForecast())}
          onDemo={!p.demoMode ? () => p.setDemoMode(true) : undefined}
        />
      )}

      <div className="analytics-grid forecast-layout">
        <article className="panel chart-panel">
          <PanelTitle
            eyebrow="OPERATIONAL BASELINE ESTIMATE"
            title="Historical consumption vs. baseline projection"
            action={<HistoryControl range={range} setRange={setRange} />}
          />
          <div className="forecast-controls panel-actions">
            <select
              className="control"
              value={medicineId}
              aria-label="Forecast medicine"
              onChange={(e) => setMedicineId(e.target.value)}
            >
              <option value="all">All medicines (network)</option>
              {p.medicines.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                </option>
              ))}
            </select>
            <select
              className="control"
              value={facilityId}
              aria-label="Forecast PHC facility"
              onChange={(e) => setFacilityId(e.target.value)}
            >
              <option value="all">All PHC clinics</option>
              {phcFacilities.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.code} · {f.name}
                </option>
              ))}
            </select>
            <select
              className="control"
              value={horizonDays}
              aria-label="Forecast horizon"
              onChange={(e) => setHorizonDays(Number(e.target.value))}
            >
              <option value={7}>7-day horizon</option>
              <option value={14}>14-day horizon</option>
              <option value={30}>30-day horizon</option>
              <option value={90}>90-day horizon</option>
            </select>
          </div>

          <div className="chart-summary">
            <strong>
              {fcData?.projected_total !== null && fcData?.projected_total !== undefined ? (
                <Count value={Math.round(fcData.projected_total)} />
              ) : loading && !error && !p.coreError ? (
                "..."
              ) : error || p.coreError ? (
                "Unavailable"
              ) : (
                "Insufficient evidence"
              )}
            </strong>
            <span>
              units estimated ({horizonDays}d)
              <br />
              {fcData?.uncertainty_lower_total !== null &&
              fcData?.uncertainty_upper_total !== null &&
              fcData?.uncertainty_lower_total !== undefined
                ? `Heuristic range ${formatNumber(Math.round(fcData.uncertainty_lower_total))}–${formatNumber(Math.round(fcData.uncertainty_upper_total))}`
                : "Uncensored observation threshold not met"}
            </span>
          </div>

          {fcData?.stale_warning && (
            <p className="muted forecast-warning">
              <strong>Stale snapshot notice:</strong> {fcData.stale_warning}
            </p>
          )}

          <Chart
            historicalSeries={fcData?.historical_series ?? []}
            forecastSeries={fcData?.forecast_series ?? []}
            horizonDays={horizonDays}
            status={fcData?.status}
            loading={loading}
            error={error}
          />
        </article>

        <article className="panel padded signal-card">
          <span className="glyph">
            <Icon name="sparkles" size={20} />
          </span>
          <PanelTitle eyebrow="METHODOLOGY & CAVEATS" title="Operational caveats" />
          <p>
            {fcData?.residual_censoring_note ??
              (error || p.coreError
                ? "Operational caveats unavailable until the forecast request succeeds."
                : loading
                  ? "Loading operational baseline caveats..."
                  : "No operational caveat metadata was returned.")}
          </p>
          <div className="info-list">
            <div>
              <span>Daily baseline rate</span>
              <b>
                {fcData?.baseline_daily_rate !== null && fcData?.baseline_daily_rate !== undefined
                  ? `${fcData.baseline_daily_rate} units/day`
                  : "Insufficient evidence"}
              </b>
            </div>
            <div>
              <span>Observation eligibility (28d)</span>
              <b>
                {fcData
                  ? `${fcData.eligible_observation_days} eligible / ${fcData.excluded_observation_days} excluded`
                  : "..."}
              </b>
            </div>
            <div>
              <span>Staleness vs. today</span>
              <b>{fcData ? `${fcData.data_staleness_days} days` : "..."}</b>
            </div>
            <div>
              <span>Accuracy evaluation</span>
              <b>{fcData?.accuracy_evaluated ? "Evaluated" : "False (not evaluated)"}</b>
            </div>
          </div>
          {fcData && fcData.limitations.length > 0 && (
            <ul className="muted limitations-list">
              {fcData.limitations.map((lim, i) => (
                <li key={i}>{lim}</li>
              ))}
            </ul>
          )}
        </article>
      </div>

      <Stats
        items={[
          [
            "Forecast window",
            `${horizonDays} days`,
            fcData
              ? `${fcData.forecast_window_start} to ${fcData.forecast_window_end}`
              : loading && !error && !p.coreError
                ? "Loading..."
                : "Unavailable",
          ],
          [
            "Methodology status",
            fcData?.status ?? (loading && !error && !p.coreError ? "loading" : "unavailable"),
            fcData?.methodology ?? "operational_baseline_estimate",
          ],
          [
            "Excluded days",
            fcData ? fcData.excluded_observation_days : error || p.coreError ? "Unavailable" : "...",
            fcData
              ? `${fcData.excluded_stockout_days} stockout · ${fcData.excluded_recovery_days} recovery`
              : "Awaiting observation summary",
          ],
        ]}
      />
    </>
  );
}

function Stockout(p: PageProps) {
  const [filter, setFilter] = useState<string>(risks.find((r) => r === p.selection) ?? "All");
  const [facilityFilter, setFacilityFilter] = useState<string>("All");
  const [data, setData] = useState<StockoutIntelligenceResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (p.selection && risks.includes(p.selection as Risk)) {
      setFilter(p.selection);
    }
  }, [p.selection]);

  const loadStockouts = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await api.getStockouts(
          {
            facility_id: facilityFilter === "All" ? undefined : facilityFilter,
            risk_tier: filter === "All" ? undefined : (filter as Risk),
            limit: 50,
          },
          signal,
        );
        setData(res);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setData(null);
        setError(err instanceof Error ? err.message : "Failed to load stockout intelligence.");
      } finally {
        setLoading(false);
      }
    },
    [facilityFilter, filter],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadStockouts(controller.signal);
    return () => controller.abort();
  }, [loadStockouts, p.dataVersion]);

  const counts: Record<Risk, number> = p.overview
    ? {
        Critical: p.overview.risk_distribution.critical,
        High: p.overview.risk_distribution.high,
        Medium: p.overview.risk_distribution.medium,
        Low: p.overview.risk_distribution.low,
      }
    : { Critical: 0, High: 0, Medium: 0, Low: 0 };
  const watchlist = data?.watchlist ?? [];
  const events = data?.events ?? [];

  return (
    <>
      <PageHeading
        eyebrow="PROACTIVE MONITORING"
        title="Stockout intelligence"
        subtitle="Facility x medicine operational coverage watchlist and recorded episode attribution."
        action={
          <Action primary icon="cart" onClick={() => p.go("procurement")}>
            Open procurement planner
          </Action>
        }
      />

      {(p.coreError || error) && (
        <ApiErrorPanel
          error={p.coreError ?? error!}
          onRetry={() => (p.coreError ? p.refresh() : void loadStockouts())}
          onDemo={!p.demoMode ? () => p.setDemoMode(true) : undefined}
        />
      )}

      <section className="stats-grid four" aria-label="Filter by risk tier">
        {risks.map((r) => (
          <button
            key={r}
            className={`panel stat risk-filter ${filter === r ? "is-selected" : ""}`}
            aria-pressed={filter === r}
            onClick={() => setFilter(filter === r ? "All" : r)}
          >
            <Badge tone={r} />
            <strong>
              {p.overview ? <Count value={counts[r] ?? 0} /> : p.coreError ? "—" : "..."}
            </strong>
            <small>{p.overview ? "Medicines in tier" : "Awaiting risk summary"}</small>
          </button>
        ))}
      </section>

      <section className="panel padded section-gap">
        <PanelTitle
          eyebrow="FACILITY X MEDICINE WATCHLIST"
          title={`Operational coverage watchlist (${!data && (error || p.coreError) ? "unavailable" : data ? watchlist.length : "..."})`}
          action={
            <div className="panel-actions">
              <select
                className="control"
                aria-label="Filter by PHC"
                value={facilityFilter}
                onChange={(e) => setFacilityFilter(e.target.value)}
              >
                <option value="All">All PHC clinics</option>
                {p.facilities
                  .filter((f) => f.facility_type === "phc")
                  .map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.code} · {f.name}
                    </option>
                  ))}
              </select>
              <select
                className="control"
                aria-label="Filter stockout risk"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
              >
                <option value="All">All risk tiers</option>
                {risks.map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </select>
            </div>
          }
        />

        {loading && !data ? (
          <p className="muted">Loading facility stockout watchlist...</p>
        ) : !data && (error || p.coreError) ? (
          <p className="muted" role="status">Stockout watchlist unavailable. Retry the request to load verified data.</p>
        ) : watchlist.length ? (
          <div className="table-scroll" tabIndex={0} role="region" aria-label="Stockout watchlist">
            <table>
              <thead>
                <tr>
                  <th>Medicine &amp; Facility</th>
                  <th>Risk</th>
                  <th>Usable / Pending</th>
                  <th>Coverage</th>
                  <th>Operational Explanation</th>
                  <th>Draft</th>
                </tr>
              </thead>
              <tbody>
                {watchlist.map((row) => {
                  const hasOpen = p.drafts.some(
                    (d) =>
                      d.status === "draft" &&
                      d.facility_id === row.facility_id &&
                      d.medicine_id === row.medicine_id,
                  );
                  return (
                    <tr key={`${row.facility_id}-${row.medicine_id}`}>
                      <td>
                        <MedicineCell
                          id={row.facility_code}
                          name={row.medicine_name}
                          category={row.facility_name}
                          open={() => p.openMedicine(row.medicine_id)}
                        />
                      </td>
                      <td>
                        <Badge tone={row.risk_tier ?? "Low"}>{row.risk_tier ?? "Unavailable"}</Badge>
                      </td>
                      <td>
                        {formatNumber(row.usable_stock)} / +{formatNumber(row.pending_in_units)}
                      </td>
                      <td>
                        {row.days_of_stock !== null ? `${row.days_of_stock}d` : "Unavailable"}
                      </td>
                      <td className="explanation-cell">
                        <small>{row.explanation}</small>
                      </td>
                      <td>
                        <button
                          className="text-button"
                          disabled={hasOpen}
                          onClick={() => void p.addDraftForPair(row.facility_id, row.medicine_id)}
                        >
                          {hasOpen ? "In draft" : "Add draft"}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty
            title="No matching watchlist pairs"
            text="Change risk tier or facility filter."
            action={
              <Action
                onClick={() => {
                  setFilter("All");
                  setFacilityFilter("All");
                }}
              >
                Show all pairs
              </Action>
            }
          />
        )}
      </section>

      <section className="panel padded">
        <PanelTitle
          eyebrow="EPISODE REGISTER"
          title={`Historical & open stockout events (${data ? data.events_total : error || p.coreError ? "unavailable" : "..."})`}
        />
        {events.length ? (
          <div className="table-scroll" tabIndex={0} role="region" aria-label="Stockout episodes">
            <table>
              <thead>
                <tr>
                  <th>Facility</th>
                  <th>Medicine</th>
                  <th>Window</th>
                  <th>Cause</th>
                  <th>Est. Unmet</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {events.map((ev) => (
                  <tr key={ev.id}>
                    <td>{ev.facility_code}</td>
                    <td>{ev.medicine_name}</td>
                    <td>
                      {ev.start_date} -&gt; {ev.end_date ?? "Open"} ({ev.stockout_days}d)
                    </td>
                    <td>
                      <b>{ev.cause}</b>
                    </td>
                    <td>
                      {ev.estimated_unmet_units !== null
                        ? `${formatNumber(ev.estimated_unmet_units)} units`
                        : "Unavailable"}
                    </td>
                    <td>
                      <Badge tone={ev.is_open ? "Critical" : "Low"}>
                        {ev.is_open ? "Open" : "Closed"}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : error || p.coreError ? (
          <p className="muted" role="status">Stockout events unavailable until the request succeeds.</p>
        ) : (
          <Empty title="No stockout events in filter" text="No stockout episodes matched the current filters." />
        )}
      </section>
    </>
  );
}

function Expiry(p: PageProps) {
  const [windowDays, setWindowDays] = useState<string>("90");
  const [facilityFilter, setFacilityFilter] = useState<string>("All");
  const [data, setData] = useState<ExpiryIntelligenceResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadExpiry = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await api.getExpiry(
          {
            window_days: windowDays === "all" ? undefined : Number(windowDays),
            facility_id: facilityFilter === "All" ? undefined : facilityFilter,
            include_expired: true,
            include_quarantined: true,
            limit: 100,
          },
          signal,
        );
        setData(res);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setData(null);
        setError(err instanceof Error ? err.message : "Failed to load expiry intelligence.");
      } finally {
        setLoading(false);
      }
    },
    [windowDays, facilityFilter],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadExpiry(controller.signal);
    return () => controller.abort();
  }, [loadExpiry, p.dataVersion]);

  const batches: ExpiryBatchItem[] = data?.items ?? [];

  return (
    <>
      <PageHeading
        eyebrow="BATCH HEALTH"
        title="Expiry intelligence"
        subtitle="FEFO-prioritized expiring, expired, and quarantined batches with explicit human review audit logging."
      />

      {(p.coreError || error) && (
        <ApiErrorPanel
          error={p.coreError ?? error!}
          onRetry={() => (p.coreError ? p.refresh() : void loadExpiry())}
          onDemo={!p.demoMode ? () => p.setDemoMode(true) : undefined}
        />
      )}

      <Stats
        items={
          data
            ? [
                [
                  "Expired / Quarantined",
                  data.expired_batches_count + data.quarantined_count,
                  `${data.expired_batches_count} expired · ${data.quarantined_count} quarantined`,
                ],
                [
                  "Expiring <= 60 days",
                  data.expiring_30d_count + data.expiring_60d_count,
                  `${data.expiring_30d_count} <=30d · ${data.expiring_60d_count} 31–60d`,
                ],
                ["Reviewed batches", data.reviewed_count, "Persisted audit timestamps"],
              ]
            : [
                ["Expired / Quarantined", error || p.coreError ? "Unavailable" : "...", "Containment summary"],
                ["Expiring <= 60 days", error || p.coreError ? "Unavailable" : "...", "FEFO cohort watch"],
                ["Reviewed batches", error || p.coreError ? "Unavailable" : "...", "Inspection log"],
              ]
        }
      />

      <section className="panel padded">
        <PanelTitle
          eyebrow="FEFO BATCH REGISTER"
          title={`Expiry watchlist (${data ? data.total : error || p.coreError ? "unavailable" : "..."})`}
          action={
            <div className="panel-actions">
              <select
                aria-label="Filter facility"
                className="control"
                value={facilityFilter}
                onChange={(e) => setFacilityFilter(e.target.value)}
              >
                <option value="All">All facilities</option>
                {p.facilities.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.code} · {f.name}
                  </option>
                ))}
              </select>
              <select
                aria-label="Expiry window"
                className="control"
                value={windowDays}
                onChange={(e) => setWindowDays(e.target.value)}
              >
                <option value="30">Next 30 days</option>
                <option value="60">Next 60 days</option>
                <option value="90">Next 90 days</option>
                <option value="all">All non-depleted batches</option>
              </select>
            </div>
          }
        />

        {loading && !data ? (
          <p className="muted">Loading expiry cohorts...</p>
        ) : !data && (error || p.coreError) ? (
          <p className="muted" role="status">Expiry data unavailable. Retry the request to load verified batches.</p>
        ) : batches.length ? (
          <div className="table-scroll" tabIndex={0} role="region" aria-label="Expiry watchlist">
            <table>
              <thead>
                <tr>
                  <th>FEFO</th>
                  <th>Medicine &amp; Batch</th>
                  <th>Facility</th>
                  <th>On hand</th>
                  <th>Expiry cohort</th>
                  <th>Review</th>
                </tr>
              </thead>
              <tbody>
                {batches.map((b) => (
                  <tr key={b.id}>
                    <td>#{b.fefo_priority_rank}</td>
                    <td>
                      <MedicineCell
                        id={b.batch_number}
                        name={b.medicine_name}
                        category={b.status}
                        open={() => p.openMedicine(b.medicine_id)}
                      />
                    </td>
                    <td>{b.facility_code}</td>
                    <td>{formatNumber(b.quantity_on_hand)}</td>
                    <td>
                      <Badge
                        tone={
                          b.cohort === "expired" || b.cohort === "quarantined"
                            ? "Critical"
                            : b.cohort === "expiring_30d"
                              ? "High"
                              : b.cohort === "expiring_60d"
                                ? "Medium"
                                : "Low"
                        }
                      >
                        {b.expiry_date
                          ? `${formatDate(b.expiry_date)} (${b.days_until_expiry}d)`
                          : b.cohort}
                      </Badge>
                    </td>
                    <td>
                      {b.reviewed_at ? (
                        <Badge tone="Low">Reviewed</Badge>
                      ) : (
                        <button
                          className="text-button"
                          onClick={() =>
                            p.confirm(
                              "Mark batch reviewed?",
                              `Record human inspection timestamp for ${b.batch_number} (${b.facility_code}). Quantities are never auto-modified.`,
                              () => p.reviewBatch(b.id),
                            )
                          }
                        >
                          Mark reviewed
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty
            title="No batches in this expiry window"
            text="Show all batches for a longer-range view."
            action={<Action onClick={() => setWindowDays("all")}>Show all batches</Action>}
          />
        )}
      </section>
    </>
  );
}

function Procurement(p: PageProps) {
  const [recs, setRecs] = useState<ProcurementRecommendationItem[]>([]);
  const [pos, setPos] = useState<PurchaseOrderOut[]>([]);
  const [redistRecs, setRedistRecs] = useState<RedistributionRecommendationItem[]>([]);
  const [transfers, setTransfers] = useState<StockTransferOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadPlanner = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [pRecs, pOrders, rRecs, trList] = await Promise.all([
        api.getProcurementRecommendations(signal),
        api.getPurchaseOrders({ limit: 15 }, signal),
        api.getRedistributionRecommendations(signal),
        api.getTransfers({ limit: 20 }, signal),
      ]);
      setRecs(pRecs.items);
      setPos(pOrders.items);
      setRedistRecs(rRecs.items);
      setTransfers(trList.items);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      setRecs([]);
      setPos([]);
      setRedistRecs([]);
      setTransfers([]);
      setError(err instanceof Error ? err.message : "Failed to load procurement & redistribution queues.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadPlanner(controller.signal);
    return () => controller.abort();
  }, [loadPlanner, p.dataVersion]);

  const openDrafts = p.drafts.filter((d) => d.status === "draft");
  const totalDraftUnits = openDrafts.reduce((sum, d) => sum + d.draft_units, 0);

  const operatorName = p.displayName ?? "Supply Operator";

  async function queueRecommendedTransfer(item: RedistributionRecommendationItem) {
    try {
      await api.createRecommendedTransfer({
        source_facility_id: item.source_facility_id,
        target_facility_id: item.target_facility_id,
        medicine_id: item.medicine_id,
        quantity: item.recommended_units,
        requested_by: operatorName,
      });
      await p.refreshSilent();
      p.toast("Redistribution transfer queued for human authorisation");
    } catch (err) {
      p.toast(err instanceof Error ? err.message : "Failed to create transfer recommendation.");
    }
  }

  function handleAuthoriseTransfer(tr: StockTransferOut) {
    p.confirm(
      "Authorise inter-facility transfer?",
      `Reserves ${formatNumber(tr.quantity)} units of ${tr.medicine_name} from ${tr.source_facility_id} for transfer to ${tr.target_facility_id}.`,
      async () => {
        try {
          await api.authoriseTransfer(tr.id, {
            authorised_by: operatorName,
            confirm: true,
            notes: "Authorised in Procurement & Redistribution Planner",
          });
          await p.refreshSilent();
          p.toast("Transfer authorised and donor batch stock reserved");
        } catch (err) {
          p.toast(err instanceof Error ? err.message : "Could not authorise transfer.");
        }
      },
    );
  }

  function handleRejectTransfer(tr: StockTransferOut) {
    p.confirm(
      "Reject recommended transfer?",
      `Cancels recommended transfer #${tr.id} (${formatNumber(tr.quantity)} units ${tr.medicine_name}) without reserving stock.`,
      async () => {
        try {
          await api.rejectTransfer(tr.id, {
            authorised_by: operatorName,
            confirm: true,
            notes: "Rejected by supply coordinator",
          });
          await p.refreshSilent();
          p.toast("Transfer recommendation rejected");
        } catch (err) {
          p.toast(err instanceof Error ? err.message : "Could not reject transfer.");
        }
      },
    );
  }

  return (
    <>
      <PageHeading
        eyebrow="HUMAN-IN-THE-LOOP REPLENISHMENT"
        title="Procurement & redistribution"
        subtitle="Operationally derived replenishment drafts and safety-checked surplus transfers. Every order and stock reservation requires explicit human confirmation."
        action={
          <div className="panel-actions">
            <button
              type="button"
              className="button secondary"
              onClick={async () => {
                try {
                  await api.downloadReportCsv(
                    "procurement_draft",
                    "stock-sense-procurement-draft.csv",
                  );
                  p.toast("Exporting procurement drafts CSV");
                } catch (error) {
                  p.toast(error instanceof Error ? error.message : "CSV export failed.");
                }
              }}
            >
              Export CSV <Icon name="download" size={16} />
            </button>
            <Action
              primary
              icon="check"
              disabled={!openDrafts.length}
              onClick={() =>
                p.confirm(
                  "Submit procurement drafts?",
                  `Submit ${openDrafts.length} draft item(s) (${formatNumber(totalDraftUnits)} total units) as ${operatorName}. External POs are never dispatched automatically.`,
                  () => p.submitDrafts(openDrafts.map((d) => d.id)),
                )
              }
            >
              Submit drafts ({openDrafts.length})
            </Action>
          </div>
        }
      />

      {(p.coreError || error) && (
        <ApiErrorPanel
          error={p.coreError ?? error!}
          onRetry={() => (p.coreError ? p.refresh() : void loadPlanner())}
          onDemo={!p.demoMode ? () => p.setDemoMode(true) : undefined}
        />
      )}

      <div className="work-grid section-gap">
        <section className="panel padded">
          <PanelTitle eyebrow="OPERATIONAL REPLENISHMENT" title={`Procurement queue (${error ? "unavailable" : recs.length})`} />
          {loading && !recs.length ? (
            <p className="muted">Calculating net positions and depot headroom...</p>
          ) : recs.length ? (
            recs.map((rec) => {
              const inDraft = rec.existing_draft_id !== null;
              return (
                <div className="compact-row" key={`${rec.facility_id}-${rec.medicine_id}`}>
                  <span>
                    <b>
                      {rec.medicine_name} · {rec.facility_code}
                    </b>
                    <small>{rec.explanation}</small>
                  </span>
                  <span>
                    {formatNumber(rec.recommended_units)} units ({rec.action_type})
                  </span>
                  <button
                    className="text-button"
                    disabled={inDraft}
                    onClick={() =>
                      void p.addDraftForPair(rec.facility_id, rec.medicine_id, rec.recommended_units)
                    }
                  >
                    {inDraft ? "In draft" : "Add draft"}
                  </button>
                </div>
              );
            })
          ) : error ? (
            <p className="muted" role="status">Recommendations unavailable until the request succeeds.</p>
          ) : (
            <Empty
              title="No replenishment deficits"
              text="All PHC clinics meet target coverage plus lead time after pending transfers & POs."
              icon="check"
            />
          )}
        </section>

        <section className="panel padded">
          <PanelTitle
            eyebrow="PERSISTED DRAFTS"
            title={`Active purchase drafts (${openDrafts.length})`}
            action={<span className="status-pill">{formatNumber(totalDraftUnits)} units</span>}
          />
          {p.coreError ? (
            <p className="muted" role="status">Drafts unavailable until the operational snapshot loads.</p>
          ) : openDrafts.length ? (
            openDrafts.map((d) => (
              <div className="draft-row" key={d.id}>
                <div>
                  <b>
                    {d.medicine_name} · {d.facility_name}
                  </b>
                  <small>
                    Recommended {formatNumber(d.recommended_units)} · {d.action_type}
                  </small>
                </div>
                <input
                  key={`${d.id}-${d.draft_units}`}
                  aria-label={`${d.medicine_name} draft units`}
                  className="control"
                  type="number"
                  min="1"
                  max="999999"
                  step="1"
                  defaultValue={d.draft_units}
                  onBlur={(e) => {
                    const value = Math.min(
                      999999,
                      Math.max(1, Math.floor(Number(e.target.value) || d.draft_units)),
                    );
                    e.target.value = String(value);
                    if (value !== d.draft_units) {
                      void p.editDraft(d.id, value);
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") e.currentTarget.blur();
                  }}
                />
                <button
                  className="icon-button"
                  aria-label={`Discard ${d.medicine_name} draft`}
                  onClick={() =>
                    p.confirm(
                      "Discard procurement draft?",
                      `Discard draft for ${d.medicine_name} at ${d.facility_name}?`,
                      () => p.removeDraft(d.id),
                    )
                  }
                >
                  <Icon name="close" size={15} />
                </button>
              </div>
            ))
          ) : (
            <Empty
              title="No open drafts"
              text="Add a replenishment recommendation to stage an order draft."
              icon="cart"
            />
          )}
        </section>
      </div>

      <div className="work-grid section-gap">
        <section className="panel padded">
          <PanelTitle
            eyebrow="SAFETY-BOUNDED SURPLUS MATCHING"
            title={`Redistribution suggestions (${error ? "unavailable" : redistRecs.length})`}
          />
          {error ? (
            <p className="muted" role="status">Redistribution suggestions unavailable until the request succeeds.</p>
          ) : redistRecs.length ? (
            redistRecs.map((item) => (
              <div
                className="compact-row"
                key={`${item.source_facility_id}-${item.target_facility_id}-${item.medicine_id}`}
              >
                <span>
                  <b>
                    {item.medicine_name}: {item.source_facility_code} -&gt; {item.target_facility_code}
                  </b>
                  <small>{item.explanation}</small>
                </span>
                <span>{formatNumber(item.recommended_units)} units</span>
                <button className="text-button" onClick={() => void queueRecommendedTransfer(item)}>
                  Stage transfer
                </button>
              </div>
            ))
          ) : (
            <Empty
              title="No eligible surplus transfers"
              text="No donor facilities currently exceed target reserve with margin-safe FEFO batches."
            />
          )}
        </section>

        <section className="panel padded">
          <PanelTitle eyebrow="TRANSFER AUTHORIZATION" title={`Inter-facility transfers (${error ? "unavailable" : transfers.length})`} />
          {error ? (
            <p className="muted" role="status">Transfer data unavailable until the request succeeds.</p>
          ) : transfers.length ? (
            transfers.slice(0, 8).map((tr) => (
              <div className="compact-row" key={tr.id}>
                <span>
                  <b>
                    {tr.medicine_name} ({tr.source_facility_id} -&gt; {tr.target_facility_id})
                  </b>
                  <small>
                    {formatNumber(tr.quantity)} units · {tr.authorised_by ? `By ${tr.authorised_by}` : "Awaiting authorisation"}
                  </small>
                </span>
                <Badge
                  tone={
                    tr.status === "recommended"
                      ? "Medium"
                      : tr.status === "rejected"
                        ? "High"
                        : "Low"
                  }
                >
                  {tr.status}
                </Badge>
                {tr.status === "recommended" && (
                  <div className="panel-actions">
                    <button className="text-button" onClick={() => handleAuthoriseTransfer(tr)}>
                      Authorise
                    </button>
                    <button className="text-button" onClick={() => handleRejectTransfer(tr)}>
                      Reject
                    </button>
                  </div>
                )}
              </div>
            ))
          ) : (
            <Empty title="No transfers found" text="Staged redistribution requests appear here." />
          )}
        </section>
      </div>

      <section className="panel padded">
        <PanelTitle eyebrow="UPSTREAM PIPELINE" title={`Recent purchase orders (${error ? "unavailable" : pos.length})`} />
        {error ? (
          <p className="muted" role="status">Purchase orders unavailable until the request succeeds.</p>
        ) : pos.length ? (
          <div className="table-scroll" tabIndex={0} role="region" aria-label="Purchase orders">
            <table>
              <thead>
                <tr>
                  <th>PO #</th>
                  <th>Medicine &amp; Facility</th>
                  <th>Supplier</th>
                  <th>Ordered / Delivered</th>
                  <th>Outstanding</th>
                  <th>Expected</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {pos.map((po) => (
                  <tr key={po.id}>
                    <td>
                      <b>{po.order_number}</b>
                    </td>
                    <td>
                      {po.medicine_name} · {po.facility_id}
                    </td>
                    <td>{po.supplier_name}</td>
                    <td>
                      {formatNumber(po.quantity_ordered)} / {formatNumber(po.quantity_delivered ?? 0)}
                    </td>
                    <td>{formatNumber(po.outstanding_quantity)}</td>
                    <td>{po.expected_delivery_date}</td>
                    <td>
                      <Badge tone={po.status === "delayed" ? "Critical" : po.status === "delivered" ? "Low" : "Medium"}>
                        {po.status}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted">No purchase orders recorded.</p>
        )}
      </section>
    </>
  );
}

const REPORT_OPTIONS: { kind: ReportKind; label: string }[] = [
  { kind: "inventory_snapshot", label: "Inventory snapshot" },
  { kind: "demand_summary", label: "Demand baseline summary" },
  { kind: "stockout_summary", label: "Stockout events summary" },
  { kind: "expiry_summary", label: "Expiry & quarantine watch" },
  { kind: "procurement_draft", label: "Procurement drafts" },
  { kind: "redistribution_summary", label: "Redistribution transfers" },
  { kind: "activity_log", label: "Activity audit log" },
];

function Reports(p: PageProps) {
  const [kind, setKind] = useState<ReportKind>("inventory_snapshot");
  const [summary, setSummary] = useState<ReportSummaryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadSummary = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await api.getReportSummary(kind, signal);
        setSummary(res);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setSummary(null);
        setError(err instanceof Error ? err.message : "Failed to load operational report.");
      } finally {
        setLoading(false);
      }
    },
    [kind],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadSummary(controller.signal);
    return () => controller.abort();
  }, [loadSummary, p.dataVersion]);

  return (
    <>
      <PageHeading
        eyebrow="DECISION SUPPORT"
        title="Reports & operational audit"
        subtitle="Preview live SQLite operational reports and download CSV exports with formula-injection neutralization."
      />

      {(p.coreError || error) && (
        <ApiErrorPanel
          error={p.coreError ?? error!}
          onRetry={() => (p.coreError ? p.refresh() : void loadSummary())}
          onDemo={!p.demoMode ? () => p.setDemoMode(true) : undefined}
        />
      )}

      <div className="work-grid">
        <section className="panel padded">
          <PanelTitle
            eyebrow="EXPORT WORKBENCH"
            title="Operational reports"
            action={
              <button
                type="button"
                className="button primary"
                onClick={async () => {
                  try {
                    await api.downloadReportCsv(kind, `stock-sense-${kind}.csv`);
                    p.toast(`Downloading ${kind} CSV`);
                  } catch (error) {
                    p.toast(error instanceof Error ? error.message : "CSV export failed.");
                  }
                }}
              >
                Download CSV <Icon name="download" size={16} />
              </button>
            }
          />
          <div className="report-form section-gap">
            <label>
              Report type
              <select
                className="control"
                value={kind}
                onChange={(e) => setKind(e.target.value as ReportKind)}
              >
                {REPORT_OPTIONS.map((opt) => (
                  <option key={opt.kind} value={opt.kind}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
            <Action icon="refresh" onClick={() => void loadSummary()}>
              Refresh preview
            </Action>
          </div>

          {loading && !summary ? (
            <p className="muted">Generating report summary...</p>
          ) : error ? (
            <p className="muted" role="status">Report preview unavailable until the request succeeds.</p>
          ) : summary && summary.rows.length > 0 ? (
            <>
              <p className="muted forecast-warning">
                {summary.title} · {summary.row_count} rows · Snapshot {summary.reference_date}
              </p>
              <div className="table-scroll" tabIndex={0} role="region" aria-label="Report preview">
                <table>
                  <thead>
                    <tr>
                      {summary.columns.map((col) => (
                        <th key={col}>{col}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {summary.rows.slice(0, 12).map((row, idx) => (
                      <tr key={idx}>
                        {row.map((cell, cIdx) => (
                          <td key={cIdx}>{cell === null || cell === "" ? "-" : String(cell)}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : (
            <Empty title="No rows returned" text="No operational records match this report type." />
          )}
        </section>

        <section className="panel padded">
          <PanelTitle eyebrow="OPERATIONAL AUDIT LOG" title={`Recent activity (${p.coreError ? "unavailable" : p.activityLogs.length})`} />
          {p.coreError ? (
            <p className="muted" role="status">Activity data unavailable until the operational snapshot loads.</p>
          ) : (
            <ActivityList items={p.activityLogs} />
          )}
        </section>
      </div>
    </>
  );
}

function ThemePreview({ id }: { id: Theme }) {
  return (
    <span className="theme-preview" data-preview={id} aria-hidden="true">
      <i />
      <span>
        <b />
        <b />
        <svg viewBox="0 0 150 38" preserveAspectRatio="none">
          <path
            d="M0 35C16 35 23 27 35 29S48 18 61 23 80 31 91 20 105 15 117 18 135 10 150 4"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
          />
        </svg>
      </span>
    </span>
  );
}

function Settings(p: PageProps) {
  const cfg = p.settingsInfo;
  const snap = p.snapshotStatus;
  const [nameInput, setNameInput] = useState(p.displayName ?? "");
  const [nameError, setNameError] = useState<string | null>(null);

  useEffect(() => {
    setNameInput(p.displayName ?? "");
  }, [p.displayName]);

  return (
    <>
      <PageHeading
        eyebrow="WORKSPACE SETTINGS"
        title="Settings & data policy"
        subtitle="Personalize your display name, workspace themes, alert preferences, and verify live backend policy parameters."
      />
      <div className="settings-grid">
        <section className="panel padded settings-data">
          <PanelTitle eyebrow="PROFILE" title="Display name" />
          <p className="muted">
            Used for personalized greetings and operator draft labels. Saved locally in this browser
            as a non-sensitive UI preference only.
          </p>
          <form
            className="profile-edit-form"
            onSubmit={(e) => {
              e.preventDefault();
              const saved = p.updateDisplayName(nameInput);
              if (!saved) {
                setNameError("Please enter a display name (1–50 characters).");
                return;
              }
              setNameError(null);
              p.toast(`Display name updated to ${saved}`);
            }}
            noValidate
          >
            <label htmlFor="settings-display-name">
              Operator display name
              <div className="profile-edit-row">
                <input
                  id="settings-display-name"
                  type="text"
                  maxLength={MAX_DISPLAY_NAME_LENGTH}
                  autoComplete="name"
                  placeholder="Enter your name"
                  value={nameInput}
                  onChange={(e) => {
                    setNameInput(e.target.value);
                    if (nameError) setNameError(null);
                  }}
                />
                <Action primary type="submit" icon="check">
                  Save name
                </Action>
              </div>
            </label>
            {nameError && (
              <p className="error-inline" role="alert">
                {nameError}
              </p>
            )}
          </form>
        </section>

        <section className="panel padded">
          <PanelTitle eyebrow="APPEARANCE" title="Theme gallery" />
          <p className="muted">Your theme is saved in this browser.</p>
          <div className="theme-gallery">
            {themes.map((t) => (
              <button
                key={t.id}
                className={p.theme === t.id ? "is-selected" : ""}
                aria-pressed={p.theme === t.id}
                onClick={() => p.setTheme(t.id)}
              >
                <ThemePreview id={t.id} />
                <span>
                  {t.label}
                  {p.theme === t.id && <Icon name="check" size={16} />}
                </span>
              </button>
            ))}
          </div>
        </section>

        <section className="panel padded">
          <PanelTitle eyebrow="PREFERENCES" title="Workspace notifications" />
          {[
            ["risk", "Stockout risk", "Show priority facility & medicine coverage alerts"],
            ["expiry", "Expiry watch", "Highlight expired and expiring batches"],
            ["forecast", "Demand baseline", "Display snapshot staleness & baseline readiness updates"],
          ].map(([id, label, text]) => (
            <label className="switch-row" key={id}>
              <span>
                <b>{label}</b>
                <small>{text}</small>
              </span>
              <input
                type="checkbox"
                role="switch"
                checked={p.preferences[id] !== false}
                onChange={(e) => p.setPreference(id, e.target.checked)}
              />
              <i />
            </label>
          ))}
          <p className="muted">Applies to the notification center for this session.</p>
        </section>

        <section className="panel padded settings-data">
          <PanelTitle
            eyebrow="OPERATIONAL BACKEND"
            title="Database, mode & policy metadata"
            action={
              <div className="panel-actions">
                {p.canUseLiveApi && (
                  <Action onClick={() => p.setDemoMode(!p.demoMode)}>
                    {p.demoMode ? "Switch to Live API" : "Switch to Demo Mode"}
                  </Action>
                )}
                <Action icon="refresh" onClick={p.refresh}>
                  Recheck snapshot
                </Action>
              </div>
            }
          />
          {cfg ? (
            <div className="info-list">
              <div>
                <span>Application / Mode</span>
                <b>
                  {cfg.app_name} v{cfg.app_version} ({cfg.read_only_mode ? "Read-only DB" : cfg.environment})
                </b>
              </div>
              <div>
                <span>Dataset</span>
                <b>
                  {cfg.dataset_name} ({cfg.dataset_version})
                </b>
              </div>
              <div>
                <span>Snapshot / History window</span>
                <b>
                  {cfg.snapshot_date} ({cfg.history_days}d · {cfg.data_staleness_days}d behind {cfg.current_calendar_date})
                </b>
              </div>
              <div>
                <span>History window / Facilities</span>
                <b>
                  {snap
                    ? `${snap.history_days_present} distinct days · ${snap.facilities_count} facilities · ${snap.medicines_count} medicines`
                    : "..."}
                </b>
              </div>
              <div>
                <span>Safety buffer / Target coverage</span>
                <b>
                  {cfg.default_safety_buffer_days}d / {cfg.default_target_coverage_days}d (Transfer margin{" "}
                  {cfg.transfer_safety_margin_days}d)
                </b>
              </div>
            </div>
          ) : (
            <p className="muted">
              {p.coreError ?? "Loading safe application settings metadata..."}
            </p>
          )}
        </section>
      </div>
    </>
  );
}

export default function Pages(props: PageProps) {
  useEffect(props.ready, [props.ready]);
  switch (props.page) {
    case "overview":
      return <Overview {...props} />;
    case "inventory":
      return <Inventory {...props} />;
    case "forecast":
      return <Forecast {...props} />;
    case "stockout":
      return <Stockout {...props} />;
    case "expiry":
      return <Expiry {...props} />;
    case "procurement":
      return <Procurement {...props} />;
    case "reports":
      return <Reports {...props} />;
    case "settings":
      return <Settings {...props} />;
  }
}
