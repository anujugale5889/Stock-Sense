import {
  Component,
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { FormEvent, PointerEvent as ReactPointerEvent, ReactNode } from "react";
import { api, ApiClientError, isDemoMode, setDemoMode as persistDemoMode } from "./api/client";
import { CAN_USE_LIVE_API } from "./api/config";
import { resetDemoStore } from "./demo/demoEngine";
import type {
  ActivityLogOut,
  DashboardOverviewResponse,
  FacilityStockSummary,
  ForecastResponse,
  MedicineDetailResponse,
  MedicineNetworkSummary,
  ProcurementDraftOut,
  ReceiveStockRequest,
  SettingsInfoResponse,
  SnapshotStatusResponse,
  SupplierSummary,
} from "./api/types";
import Icon from "./Icon";
import { Action, Badge, Empty, Logo, Modal } from "./ui";
import {
  addDaysIso,
  daysFromSnapshot,
  formatDate,
  formatDateTime,
  formatNumber,
  getInitials,
  loadSavedDisplayName,
  navigation,
  saveDisplayName,
  themes,
  todayIsoDate,
} from "./workspace";
import type { Page, Theme } from "./workspace";

const Pages = lazy(() => import("./Pages"));
const hashPage = (): Page =>
  navigation.find((p) => p.id === location.hash.slice(1))?.id ?? "overview";
const storageKey = "stock-sense-theme";

export interface LiveUpdate {
  id: string;
  preferenceKey: string;
  icon: "alert" | "clock" | "trend";
  tone: "critical" | "medium" | "high";
  title: string;
  description: string;
  time: string;
  page: Page;
  selection?: string;
}

function initialTheme(): Theme {
  try {
    const saved = localStorage.getItem(storageKey);
    return themes.find((t) => t.id === saved)?.id ?? "emerald-dark";
  } catch {
    return "emerald-dark";
  }
}

function WelcomePrompt({
  theme,
  onSave,
}: {
  theme: Theme;
  onSave: (name: string) => string | null;
}) {
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const inputId = "welcome-display-name";
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    return () => {
      if (dialog.open) dialog.close();
      window.requestAnimationFrame(() => {
        document.getElementById("main-content")?.focus({ preventScroll: true });
      });
    };
  }, []);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const saved = onSave(name);
    if (!saved) {
      setError("Please enter your name (1–50 characters).");
      return;
    }
    setError(null);
  }

  return (
    <dialog
      ref={dialogRef}
      className="welcome-screen"
      aria-labelledby="welcome-heading"
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          setError("Enter your display name to continue.");
          inputRef.current?.focus();
        }
      }}
      onCancel={(event) => {
        event.preventDefault();
      }}
    >
      <div className="intro-orbit" aria-hidden="true" />
      <div className="welcome-card">
        <div className="welcome-head">
          <Logo theme={theme} />
          <span className="eyebrow accent">
            <i /> PERSONALIZED WORKSPACE
          </span>
          <h1 id="welcome-heading">Welcome to STOCK SENSE</h1>
          <p className="welcome-question">What should we call you?</p>
        </div>
        <form className="welcome-form" onSubmit={handleSubmit} noValidate>
          <label htmlFor={inputId}>
            Display name
            <input
              id={inputId}
              ref={inputRef}
              type="text"
              autoFocus
              maxLength={50}
              autoComplete="name"
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? "welcome-error" : undefined}
              placeholder="Enter your name"
              value={name}
              onChange={(e) => {
                setName(e.target.value);
                if (error) setError(null);
              }}
            />
          </label>
          {error && (
            <p id="welcome-error" className="error-inline" role="alert">
              {error}
            </p>
          )}
          <Action primary type="submit" icon="arrow">
            Continue
          </Action>
        </form>
        <p className="welcome-note">
          Saved locally in this browser for personalized greetings only.
        </p>
      </div>
    </dialog>
  );
}

function Intro({
  ready,
  theme,
  onComplete,
}: {
  ready: boolean;
  theme: Theme;
  onComplete: () => void;
}) {
  useEffect(() => {
    if (!ready) return;
    const timer = window.setTimeout(onComplete, 480);
    return () => window.clearTimeout(timer);
  }, [ready, onComplete]);

  return (
    <div
      className={`intro${ready ? " is-ready" : ""}`}
      role={ready ? undefined : "status"}
      aria-hidden={ready || undefined}
      onAnimationEnd={(event) => {
        if (ready && event.target === event.currentTarget) onComplete();
      }}
    >
      <div className="intro-orbit" aria-hidden="true" />
      <Logo theme={theme} />
      <strong>Stock Sense</strong>
      <p>Medicine supply intelligence</p>
      <div className="load-track">
        <i />
      </div>
      <span className="sr-only">Loading workspace</span>
    </div>
  );
}

function Skeleton({ page }: { page: Page }) {
  return (
    <section className="skeleton" role="status" aria-label="Loading workspace">
      <i className="skeleton-heading" />
      {page === "overview" && (
        <div className="kpi-grid">
          {[0, 1, 2, 3].map((i) => (
            <i key={i} />
          ))}
        </div>
      )}
      <div
        className={`skeleton-main${page === "overview" || page === "forecast" ? " skeleton-chart" : " skeleton-table"}`}
      >
        {[0, 1, 2, 3, 4].map((i) => (
          <i key={i} />
        ))}
      </div>
    </section>
  );
}

class WorkspaceBoundary extends Component<
  { children: ReactNode; onError: () => void },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch() {
    this.props.onError();
  }
  render() {
    return this.state.failed ? (
      <div className="panel">
        <Empty
          icon="alert"
          title="Workspace could not open"
          text="The workspace encountered an unexpected UI error. Reload to retry."
          action={
            <Action primary icon="refresh" onClick={() => window.location.reload()}>
              Reload workspace
            </Action>
          }
        />
      </div>
    ) : (
      this.props.children
    );
  }
}

function Navigation({
  active,
  theme,
  go,
  pinned,
  toggle,
  mobile = false,
}: {
  active: Page;
  theme: Theme;
  go: (page: Page) => void;
  pinned?: boolean;
  toggle?: () => void;
  mobile?: boolean;
}) {
  const navRef = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const nav = navRef.current;
    if (!nav) return;
    const anchor = nav.querySelector<HTMLElement>("[aria-current='page']");
    if (!anchor) return;
    const sync = () => nav.style.setProperty("--active-offset", `${anchor.offsetTop}px`);
    sync();
    const observer = new ResizeObserver(sync);
    observer.observe(nav);
    observer.observe(anchor);
    return () => observer.disconnect();
  }, [active]);
  return (
    <>
      {!mobile && (
        <a
          className="dock-brand"
          href="#overview"
          onClick={(e) => {
            e.preventDefault();
            go("overview");
          }}
          aria-label="Stock Sense home"
        >
          <Logo theme={theme} />
          <span className="dock-label">
            <b>Stock Sense</b>
            <small>Supply intelligence</small>
          </span>
        </a>
      )}
      <nav className="dock-nav" ref={navRef} aria-label="Workspace">
        <i className="active-tile" aria-hidden="true" />
        {navigation.map((item, i) => (
          <a
            key={item.id}
            href={`#${item.id}`}
            aria-current={active === item.id ? "page" : undefined}
            aria-label={item.label}
            className={i === 6 ? "dock-divider" : undefined}
            onClick={(e) => {
              if (!e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
                e.preventDefault();
                go(item.id);
              }
            }}
          >
            <Icon name={item.icon} size={19} />
            <span className="dock-label">{item.label}</span>
            {!mobile && (
              <span className="dock-tip" aria-hidden="true">
                {item.label}
              </span>
            )}
          </a>
        ))}
      </nav>
      {!mobile && (
        <div className="dock-footer">
          <button
            className="dock-toggle"
            aria-label={pinned ? "Collapse navigation" : "Expand navigation"}
            aria-expanded={pinned}
            onClick={toggle}
          >
            <Icon name="chevron" size={18} />
            <span className="dock-label">{pinned ? "Collapse dock" : "Pin dock open"}</span>
          </button>
        </div>
      )}
    </>
  );
}

type Popover = "theme" | "notifications" | "profile" | null;
function Header({
  page,
  theme,
  setTheme,
  open,
  go,
  freshness,
  loadError,
  readOnlyMode,
  demoMode,
  snapshotDate,
  liveUpdates,
  read,
  preferences,
  markRead,
  displayName,
}: {
  page: Page;
  theme: Theme;
  setTheme: (value: Theme) => void;
  open: (value: "navigation" | "search" | "profile") => void;
  go: (page: Page, selection?: string) => void;
  freshness: number | null;
  loadError: string | null;
  readOnlyMode: boolean;
  demoMode: boolean;
  snapshotDate?: string;
  liveUpdates: LiveUpdate[];
  read: string[];
  preferences: Record<string, boolean>;
  markRead: (ids: string[]) => void;
  displayName: string | null;
}) {
  const operatorLabel = displayName ?? "Supply Operator";
  const initials = getInitials(displayName);
  const [popover, setPopover] = useState<Popover>(null);
  const root = useRef<HTMLDivElement>(null);
  const notifications = liveUpdates.filter((x) => preferences[x.preferenceKey] !== false);
  const unread = notifications.filter((x) => !read.includes(x.id));
  useEffect(() => {
    if (!popover) return;
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setPopover(null);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !document.querySelector("dialog[open]")) {
        setPopover(null);
        root.current?.querySelector<HTMLElement>(`[data-popover='${popover}']`)?.focus();
      }
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [popover]);
  const toggle = (value: Popover) => setPopover((current) => (current === value ? null : value));
  return (
    <header className="topbar">
      <div className="header-brand">
        <button
          className="icon-button mobile-trigger"
          onClick={() => open("navigation")}
          aria-label="Open navigation"
        >
          <Icon name="menu" size={19} />
        </button>
        <div>
          <strong>
            Stock Sense<span>.</span>
          </strong>
          <div className="breadcrumb">
            Workspace <Icon name="chevron" size={11} />{" "}
            <span>{navigation.find((x) => x.id === page)?.label}</span>
          </div>
        </div>
      </div>
      <div className="top-actions" ref={root}>
        <button
          className="search-trigger"
          aria-label="Search workspace"
          onClick={() => {
            setPopover(null);
            open("search");
          }}
        >
          <Icon name="search" size={16} />
          <span>Search workspace</span>
          <kbd>
            <span>Ctrl</span> K
          </kbd>
        </button>
        {demoMode ? (
          <span
            className="freshness demo-pill"
            title="Demo Mode active — displaying deterministic simulated supply intelligence"
          >
            <i />
            DEMO MODE
          </span>
        ) : (
          <span
            className={`freshness${loadError ? " is-offline" : ""}`}
            title={
              loadError
                ? loadError
                : freshness
                  ? `Snapshot ${snapshotDate ?? "ready"} checked at ${new Date(freshness).toLocaleTimeString()}${readOnlyMode ? " (Read-only DB)" : ""}`
                  : "Connecting to Stock Sense backend..."
            }
          >
            <i />
            {loadError
              ? "API offline"
              : freshness
                ? readOnlyMode
                  ? "Verified (RO)"
                  : "API connected"
                : "Connecting..."}
          </span>
        )}
        <div className="popover-anchor">
          <button
            className="icon-button"
            data-popover="theme"
            aria-label="Select color theme"
            aria-expanded={popover === "theme"}
            onClick={() => toggle("theme")}
          >
            <Icon name={theme.endsWith("dark") ? "moon" : "sun"} size={17} />
          </button>
          {popover === "theme" && (
            <div className="popover theme-popover">
              <span className="eyebrow">QUICK APPEARANCE</span>
              {themes.map((t) => (
                <button
                  key={t.id}
                  aria-pressed={theme === t.id}
                  onClick={() => {
                    setTheme(t.id);
                    setPopover(null);
                    root.current?.querySelector<HTMLElement>("[data-popover='theme']")?.focus();
                  }}
                >
                  <i data-swatch={t.id} />
                  {t.label}
                  {theme === t.id && <Icon name="check" size={15} />}
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="popover-anchor">
          <button
            className="icon-button bell"
            data-popover="notifications"
            aria-label="Notifications"
            aria-expanded={popover === "notifications"}
            onClick={() => toggle("notifications")}
          >
            <Icon name="bell" size={18} />
            {unread.length > 0 && <i />}
          </button>
          {popover === "notifications" && (
            <div className="popover notification-popover">
              <div className="popover-head">
                <div>
                  <span className="eyebrow">NOTIFICATION CENTER</span>
                  <h2>Supply updates</h2>
                </div>
                <button
                  className="text-button"
                  disabled={!unread.length}
                  onClick={() => markRead(unread.map((n) => n.id))}
                >
                  Mark all read
                </button>
              </div>
              {notifications.length ? (
                notifications.map((n) => (
                  <button
                    className="list-row"
                    key={n.id}
                    onClick={() => {
                      markRead([n.id]);
                      setPopover(null);
                      go(n.page, n.selection);
                    }}
                  >
                    <span className={`glyph tone-${n.tone}`}>
                      <Icon name={n.icon} size={16} />
                    </span>
                    <span>
                      <b>{n.title}</b>
                      <small>{n.description}</small>
                    </span>
                    <time>{n.time}</time>
                    {!read.includes(n.id) && <i className="unread-dot" />}
                  </button>
                ))
              ) : (
                <Empty
                  title={loadError ? "Supply updates unavailable" : "No updates to show"}
                  text={
                    loadError
                      ? "Reconnect to the operational backend to load current supply updates."
                      : "Enable notification categories in Settings."
                  }
                />
              )}
            </div>
          )}
        </div>
        <div className="popover-anchor">
          <button
            className="avatar"
            data-popover="profile"
            aria-label="Open profile menu"
            aria-expanded={popover === "profile"}
            onClick={() => toggle("profile")}
          >
            {initials}
          </button>
          {popover === "profile" && (
            <div className="popover profile-popover">
              <div className="profile-summary">
                <span className="avatar">{initials}</span>
                <span>
                  <b>{operatorLabel}</b>
                  <small>Supply operations</small>
                </span>
              </div>
              <button
                onClick={() => {
                  setPopover(null);
                  open("profile");
                }}
              >
                <Icon name="user" size={16} /> Edit profile name
              </button>
              <button
                onClick={() => {
                  setPopover(null);
                  go("settings");
                }}
              >
                <Icon name="settings" size={16} /> Workspace settings
              </button>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}

function Search({
  medicines,
  unavailable,
  close,
  go,
  openMedicine,
}: {
  medicines: MedicineNetworkSummary[];
  unavailable: boolean;
  close: () => void;
  go: (page: Page) => void;
  openMedicine: (id: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(0);
  const text = query.trim().toLowerCase();
  const results = [
    ...(text
      ? medicines
          .filter((m) =>
            `${m.name} ${m.category} ${m.earliest_expiry_batch ?? ""}`.toLowerCase().includes(text),
          )
          .map((m) => ({
            id: m.id,
            title: m.name,
            detail: `${m.earliest_expiry_batch ?? m.id} · ${m.category}`,
            icon: "box" as const,
            run: () => {
              go("inventory");
              openMedicine(m.id);
            },
          }))
      : []),
    ...navigation
      .filter((item) => !text || item.label.toLowerCase().includes(text))
      .map((item) => ({
        id: item.id,
        title: item.label,
        detail: "Open workspace",
        icon: item.icon,
        run: () => go(item.id),
      })),
  ];
  const current = Math.min(selected, Math.max(0, results.length - 1));
  const run = (index: number) => {
    const item = results[index];
    if (!item) return;
    close();
    item.run();
  };
  return (
    <Modal title="Quick search" eyebrow="COMMAND PALETTE" variant="search-modal" close={close}>
      <label className="field-search search-input">
        <Icon name="search" size={18} />
        <input
          data-initial-focus
          placeholder="Search operational medicines, batches, or workspaces..."
          value={query}
          maxLength={80}
          onChange={(e) => {
            setQuery(e.target.value);
            setSelected(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setSelected((i) => Math.min(results.length - 1, i + 1));
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setSelected((i) => Math.max(0, i - 1));
            } else if (e.key === "Enter") {
              e.preventDefault();
              run(current);
            }
          }}
        />
      </label>
      <div className="search-results">
        {results.length ? (
          results.map((item, index) => (
            <button
              key={item.id}
              type="button"
              className={`list-row${index === current ? " is-selected" : ""}`}
              onPointerEnter={() => setSelected(index)}
              onClick={() => run(index)}
            >
              <span className="glyph">
                <Icon name={item.icon} size={16} />
              </span>
              <span>
                <b>{item.title}</b>
                <small>{item.detail}</small>
              </span>
              <Icon name="arrow" size={14} />
            </button>
          ))
        ) : (
          <Empty
            title={unavailable ? "Operational search unavailable" : "No results"}
            text={
              unavailable
                ? "Medicine and batch search is unavailable until the backend reconnects. You can still search workspace names."
                : "Try a medicine name, batch number, or workspace name."
            }
          />
        )}
      </div>
      <div className="search-footer" aria-hidden="true">
        <span>↑↓ Navigate</span>
        <span>↵ Open</span>
        <span>Esc Close</span>
      </div>
    </Modal>
  );
}

function MedicineDetail({
  medicine: m,
  close,
  addDraftForPair,
  go,
  hasDraft,
}: {
  medicine: MedicineNetworkSummary;
  close: () => void;
  addDraftForPair: (facilityId: string, medicineId: string) => Promise<void>;
  go: (page: Page, selection?: string) => void;
  hasDraft: boolean;
}) {
  const [detail, setDetail] = useState<MedicineDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    api
      .getMedicineDetail(m.id, controller.signal)
      .then((res) => setDetail(res))
      .catch((err) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load medicine batches.");
      })
      .finally(() => setLoading(false));
    return () => controller.abort();
  }, [m.id]);

  const lowestPhc = useMemo(() => {
    const phcs = (detail?.medicine.facility_positions ?? m.facility_positions).filter(
      (f) => f.facility_type === "phc",
    );
    return [...phcs].sort((a, b) => (a.coverage_days ?? 999) - (b.coverage_days ?? 999))[0];
  }, [detail, m.facility_positions]);

  const activeMed = detail?.medicine ?? m;

  return (
    <Modal title={activeMed.name} eyebrow="MEDICINE PROFILE" variant="side-modal" close={close}>
      <p className="muted">
        {activeMed.category} · {activeMed.preferred_supplier_name}
      </p>
      <div className="medicine-hero">
        <span className="glyph">
          <Icon name="box" size={23} />
        </span>
        <div>
          <strong>{formatNumber(activeMed.usable_stock)}</strong>
          <span>usable {activeMed.unit}s</span>
        </div>
        <Badge tone={activeMed.risk_tier ?? "Low"}>{activeMed.risk_tier ?? "Unavailable"}</Badge>
      </div>
      <dl className="detail-grid">
        <div>
          <dt>Physical / Reserved</dt>
          <dd>
            {formatNumber(activeMed.physical_stock)} / {formatNumber(activeMed.reserved_stock)}
          </dd>
        </div>
        <div>
          <dt>Network coverage</dt>
          <dd>
            {activeMed.coverage_days !== null ? `${activeMed.coverage_days} days` : "Unavailable"}
          </dd>
        </div>
        <div>
          <dt>Trailing daily use</dt>
          <dd>
            {activeMed.trailing_daily_use !== null
              ? `${activeMed.trailing_daily_use} units`
              : "Insufficient obs"}
          </dd>
        </div>
        <div>
          <dt>Quarantined</dt>
          <dd>{formatNumber(activeMed.quarantined_stock)} units</dd>
        </div>
      </dl>

      <span className="eyebrow">ACTIVE FEFO BATCHES ({detail?.batches.length ?? "..."})</span>
      {loading ? (
        <p className="muted">Loading facility batches...</p>
      ) : error ? (
        <p className="muted">{error}</p>
      ) : detail && detail.batches.length > 0 ? (
        detail.batches.slice(0, 4).map((b) => (
          <div className="detail-batch" key={b.id}>
            <div>
              <b>
                {b.batch_number} · {b.facility_code}
              </b>
              <small>
                {formatNumber(b.usable_quantity)} usable ·{" "}
                {b.expiry_date ? `Exp ${formatDate(b.expiry_date)}` : "No expiry"}
              </small>
            </div>
            <Badge
              tone={
                b.status === "quarantined"
                  ? "Critical"
                  : (b.days_until_expiry ?? 999) <= 60
                    ? "Medium"
                    : "Low"
              }
            >
              {b.status === "quarantined"
                ? "Quarantined"
                : b.days_until_expiry !== null
                  ? `${b.days_until_expiry}d left`
                  : b.status}
            </Badge>
          </div>
        ))
      ) : (
        <p className="muted">No non-depleted batches found.</p>
      )}

      <div className="modal-actions">
        <Action
          onClick={() => {
            close();
            go("forecast", activeMed.id);
          }}
          icon="trend"
        >
          View forecast
        </Action>
        <Action
          primary
          icon={hasDraft ? "arrow" : "cart"}
          onClick={async () => {
            if (hasDraft) {
              close();
              go("procurement");
            } else if (lowestPhc) {
              await addDraftForPair(lowestPhc.facility_id, activeMed.id);
              close();
            }
          }}
        >
          {hasDraft ? "View draft" : "Draft for lowest PHC"}
        </Action>
      </div>
    </Modal>
  );
}

function ReceiveStock({
  facilities,
  medicines,
  referenceDate,
  operatorName,
  close,
  receive,
}: {
  facilities: FacilityStockSummary[];
  medicines: MedicineNetworkSummary[];
  referenceDate: string;
  operatorName: string;
  close: () => void;
  receive: (payload: ReceiveStockRequest) => Promise<void>;
}) {
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) return;
    const data = new FormData(event.currentTarget);
    const facilityId = String(data.get("facility_id") || "").trim();
    const medicineId = String(data.get("medicine_id") || "").trim();
    const batchNumber = String(data.get("batch_number") || "").trim();
    const expiryDate = String(data.get("expiry_date") || "").trim();
    const receivedDate = String(data.get("received_date") || referenceDate).trim();
    const units = Number(data.get("units"));

    if (!facilityId || !medicineId) {
      setError("Please select both a receiving facility and medicine.");
      return;
    }
    if (!batchNumber || batchNumber.length > 40) {
      setError("Batch number is required (1–40 characters).");
      return;
    }
    if (!Number.isInteger(units) || units <= 0 || units > 999999) {
      setError("Units must be a whole number between 1 and 999,999.");
      return;
    }
    if (expiryDate && receivedDate && expiryDate <= receivedDate) {
      setError("Expiry date must be later than the receipt date.");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      await receive({
        facility_id: facilityId,
        medicine_id: medicineId,
        batch_number: batchNumber,
        expiry_date: expiryDate || undefined,
        units,
        received_date: receivedDate || referenceDate,
        reference_code: String(data.get("reference_code") || "").trim() || undefined,
        notes: String(data.get("notes") || "").trim() || undefined,
        recorded_by: operatorName,
      });
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to record inventory receipt.",
      );
      setSubmitting(false);
    }
  }

  const defaultBatch = `GRN-${referenceDate.replace(/-/g, "").slice(2)}`;
  const defaultExpiry = addDaysIso(referenceDate, 365);

  return (
    <Modal title="Receive stock" eyebrow="OPERATIONAL LEDGER" close={close}>
      <p className="muted">
        Records a validated batch receipt into the inventory ledger. Historical daily consumption
        is never altered.
      </p>
      {error && (
        <p className="muted error-inline" role="alert">
          {error}
        </p>
      )}
      {(!facilities.length || !medicines.length) && (
        <p className="muted" role="status">
          A facility and medicine list are required before a receipt can be recorded.
        </p>
      )}
      <form className="receive-form" onSubmit={submit} noValidate>
        <label>
          Receiving facility
          <select data-initial-focus name="facility_id" className="control" defaultValue={facilities[0]?.id ?? ""} required>
            {!facilities.length && (
              <option value="" disabled>
                No facilities available
              </option>
            )}
            {facilities.map((f) => (
              <option value={f.id} key={f.id}>
                {f.code} · {f.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Medicine
          <select name="medicine_id" className="control" defaultValue={medicines[0]?.id ?? ""} required>
            {!medicines.length && (
              <option value="" disabled>
                No medicines available
              </option>
            )}
            {medicines.map((m) => (
              <option value={m.id} key={m.id}>
                {m.name} ({m.category})
              </option>
            ))}
          </select>
        </label>
        <label>
          Batch number
          <input
            name="batch_number"
            type="text"
            className="control"
            defaultValue={defaultBatch}
            maxLength={40}
            required
          />
        </label>
        <label>
          Expiry date
          <input
            name="expiry_date"
            type="date"
            className="control"
            defaultValue={defaultExpiry}
          />
        </label>
        <label>
          Units received
          <input
            name="units"
            type="number"
            className="control"
            placeholder="e.g. 250"
            min="1"
            max="999999"
            step="1"
            required
          />
        </label>
        <label>
          Reference / GRN code
          <input
            name="reference_code"
            type="text"
            className="control"
            placeholder="e.g. GRN-YYYY-014"
            maxLength={64}
          />
        </label>
        <label>
          Receipt notes (optional)
          <input
            name="notes"
            type="text"
            className="control"
            placeholder="Cold-chain check or inspection note"
            maxLength={255}
          />
        </label>
        <div className="modal-actions">
          <Action onClick={close}>Cancel</Action>
          <Action
            primary
            type="submit"
            icon="check"
            disabled={submitting || !facilities.length || !medicines.length}
          >
            {submitting ? "Recording..." : "Record receipt"}
          </Action>
        </div>
      </form>
    </Modal>
  );
}

function Explanation({
  forecast,
  close,
}: {
  forecast?: ForecastResponse | null;
  close: () => void;
}) {
  return (
    <Modal
      title="Baseline projection explained"
      eyebrow="METHODOLOGY TRANSPARENCY"
      variant="side-modal"
      close={close}
    >
      <p className="muted">
        {forecast ? `${forecast.medicine_name} · ${forecast.facility_name}` : "Operational baseline"}
      </p>
      <div className="medicine-hero">
        <span className="glyph">
          <Icon name="sparkles" size={22} />
        </span>
        <div>
          <strong>
            {forecast?.projected_total !== null && forecast?.projected_total !== undefined
              ? formatNumber(Math.round(forecast.projected_total))
              : "Insufficient"}
          </strong>
          <span>
            {forecast?.projected_total !== null && forecast?.projected_total !== undefined
              ? `estimated units over ${forecast.horizon_days} days`
              : "baseline observations"}
          </span>
        </div>
      </div>
      <div className="explanation">
        <h3>Operational heuristic basis</h3>
        <p>
          {forecast
            ? `Uses trailing 28-day PHC dispensed observations filtered by operational heuristics (${forecast.eligible_observation_days} eligible, ${forecast.excluded_observation_days} excluded days). Daily baseline: ${forecast.baseline_daily_rate ?? "Unavailable"} units.`
            : "Loads operational historical consumption filtered by conservative heuristics."}
        </p>
        <h3>Censoring &amp; staleness caveats</h3>
        <p>
          {forecast?.residual_censoring_note ??
            "Operational heuristics cannot prove uncensored latent demand."}
        </p>
        {forecast?.stale_warning && <p>{forecast.stale_warning}</p>}
        <p>
          <strong>Accuracy evaluated:</strong>{" "}
          {forecast?.accuracy_evaluated ? "Yes" : "False — no live holdout evaluation claimed."}
        </p>
      </div>
    </Modal>
  );
}

function ProfileModal({
  operatorName,
  initials,
  initialValue,
  onSave,
  openSettings,
  close,
}: {
  operatorName: string;
  initials: string;
  initialValue: string;
  onSave: (value: string) => string | null;
  openSettings: () => void;
  close: () => void;
}) {
  const [name, setName] = useState(initialValue);
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const saved = onSave(name);
    if (!saved) {
      setError("Please enter a display name (1–50 characters).");
      return;
    }
    setError(null);
  }

  return (
    <Modal title={operatorName} eyebrow="OPERATOR PROFILE" close={close}>
      <div className="profile-summary">
        <span className="avatar">{initials}</span>
        <span>
          <b>Supply operations</b>
          <small>Local workspace profile · saved in browser</small>
        </span>
      </div>
      <form className="profile-edit-form" onSubmit={submit} noValidate>
        <label htmlFor="profile-display-name">
          Display name
          <div className="profile-edit-row">
            <input
              id="profile-display-name"
              data-initial-focus
              type="text"
              maxLength={50}
              autoComplete="name"
              placeholder="Enter your name"
              value={name}
              onChange={(e) => {
                setName(e.target.value);
                if (error) setError(null);
              }}
            />
            <Action primary type="submit" icon="check">
              Save name
            </Action>
          </div>
        </label>
        {error && (
          <p className="error-inline" role="alert">
            {error}
          </p>
        )}
      </form>
      <div className="modal-actions">
        <Action onClick={openSettings} icon="settings">
          Workspace settings
        </Action>
      </div>
    </Modal>
  );
}

type Overlay =
  | { type: "navigation" | "search" | "profile" | "receive" | "activity" }
  | { type: "medicine"; id: string }
  | { type: "explain"; forecast?: ForecastResponse | null }
  | { type: "confirm"; title: string; copy: string; run: () => void | Promise<void> };

export default function App() {
  const [page, setPage] = useState<Page>(hashPage);
  const [selection, setSelection] = useState<string>();
  const [theme, setThemeState] = useState(initialTheme);
  const [displayName, setDisplayNameState] = useState<string | null>(loadSavedDisplayName);
  const [pinned, setPinned] = useState(false);
  const [hoverDismissed, setHoverDismissed] = useState(false);
  const [overlay, setOverlay] = useState<Overlay | null>(null);
  const [ready, setReady] = useState(false);
  const [intro, setIntro] = useState(
    () => !window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const operatorName = displayName ?? "Supply Operator";
  const operatorInitials = getInitials(displayName);

  // Live backend operational state (zero hardcoded fallback data)
  const [coreLoading, setCoreLoading] = useState(true);
  const [coreError, setCoreError] = useState<string | null>(null);
  const [overview, setOverview] = useState<DashboardOverviewResponse | null>(null);
  const [snapshotStatus, setSnapshotStatus] = useState<SnapshotStatusResponse | null>(null);
  const [facilities, setFacilities] = useState<FacilityStockSummary[]>([]);
  const [medicines, setMedicines] = useState<MedicineNetworkSummary[]>([]);
  const [suppliers, setSuppliers] = useState<SupplierSummary[]>([]);
  const [drafts, setDrafts] = useState<ProcurementDraftOut[]>([]);
  const [activityLogs, setActivityLogs] = useState<ActivityLogOut[]>([]);
  const [settingsInfo, setSettingsInfo] = useState<SettingsInfoResponse | null>(null);
  const [demoMode, setDemoModeState] = useState<boolean>(isDemoMode);
  const [freshness, setFreshness] = useState<number | null>(null);
  const [dataVersion, setDataVersion] = useState(0);

  const [read, setRead] = useState<string[]>([]);
  const [preferences, setPreferences] = useState<Record<string, boolean>>({});
  const [message, setMessage] = useState<{ id: number; text: string } | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const contentRef = useRef<HTMLDivElement>(null);
  const ambientRef = useRef<HTMLDivElement>(null);
  const toastId = useRef(0);
  const pointerFrame = useRef(0);
  const pointerTarget = useRef<{
    element: HTMLElement;
    rect: DOMRect;
    x: number;
    y: number;
  } | null>(null);
  const motion = useRef({
    reduced: window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    fine: window.matchMedia("(hover: hover) and (pointer: fine)").matches,
  }).current;

  const markReady = useCallback(() => setReady(true), []);
  const close = () => setOverlay(null);
  const toast = useCallback((text: string) => {
    setMessage({ id: ++toastId.current, text });
  }, []);

  const loadCoreData = useCallback(async (signal?: AbortSignal, notify = false) => {
    setCoreLoading(true);
    setCoreError(null);
    try {
      const [ov, snap, fac, med, sup, dr, act, cfg] = await Promise.all([
        api.getOverview(signal),
        api.getSnapshotStatus(signal),
        api.getFacilities(signal),
        api.getMedicines(signal),
        api.getSuppliers(signal),
        api.getProcurementDrafts(null, signal),
        api.getActivityLogs({ limit: 40 }, signal),
        api.getSettingsInfo(signal),
      ]);
      setOverview(ov);
      setSnapshotStatus(snap);
      setFacilities(fac.items);
      setMedicines(med.items);
      setSuppliers(sup.items);
      setDrafts(dr.items);
      setActivityLogs(act.items);
      setSettingsInfo(cfg);
      setFreshness(Date.now());
      setReady(true);
      if (notify) toast(isDemoMode() ? "Simulated Demo Mode data refreshed" : "Operational snapshot verified from backend");
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      const msg = err instanceof Error ? err.message : "Failed to load operational backend data.";
      setOverview(null);
      setSnapshotStatus(null);
      setFacilities([]);
      setMedicines([]);
      setSuppliers([]);
      setDrafts([]);
      setActivityLogs([]);
      setSettingsInfo(null);
      setFreshness(null);
      setCoreError(msg);
      setReady(true);
      if (notify) toast(msg);
    } finally {
      setCoreLoading(false);
    }
  }, [toast]);

  const toggleDemoMode = useCallback(
    async (enabled: boolean) => {
      const next = persistDemoMode(enabled);
      setDemoModeState(next);
      setCoreError(null);
      if (next) resetDemoStore();
      await loadCoreData(undefined, true);
      setDataVersion((v) => v + 1);
    },
    [loadCoreData],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadCoreData(controller.signal, false);
    return () => controller.abort();
  }, [loadCoreData]);

  const refreshAll = useCallback(
    async (notify = false) => {
      await loadCoreData(undefined, notify);
      setDataVersion((v) => v + 1);
    },
    [loadCoreData],
  );

  const liveUpdates = useMemo<LiveUpdate[]>(() => {
    const items: LiveUpdate[] = [];
    if (overview?.alerts.length) {
      for (const a of overview.alerts.slice(0, 4)) {
        const isExpiry = a.kind === "near_expiry" || a.kind === "quarantined_batch";
        const isDelayedPo = a.kind === "delayed_purchase_order";
        items.push({
          id: `alert-${a.id}`,
          preferenceKey: isExpiry ? "expiry" : "risk",
          icon: isExpiry ? "clock" : "alert",
          tone: a.severity === "Critical" ? "critical" : a.severity === "High" ? "high" : "medium",
          title: a.title,
          description: a.detail,
          time: a.event_date,
          page: isExpiry ? "expiry" : isDelayedPo ? "procurement" : "stockout",
          selection: a.severity === "Critical" && !isExpiry && !isDelayedPo ? "Critical" : undefined,
        });
      }
    }
    if (settingsInfo) {
      items.push({
        id: "forecast",
        preferenceKey: "forecast",
        icon: "trend",
        tone: "high",
        title: `Historical snapshot baseline (${settingsInfo.snapshot_date})`,
        description: `${settingsInfo.data_staleness_days} days behind calendar date · baseline heuristics ready`,
        time: settingsInfo.snapshot_date,
        page: "forecast",
      });
    }
    return items;
  }, [overview, settingsInfo]);

  const openMedicine = (id: string) => setOverlay({ type: "medicine", id });
  const confirm = (title: string, copy: string, run: () => void | Promise<void>) =>
    setOverlay({ type: "confirm", title, copy, run });

  function go(next: Page, value?: string) {
    if (hashPage() !== next) history.pushState(null, "", `#${next}`);
    setPage(next);
    setSelection(value);
    setOverlay((current) => (current?.type === "navigation" ? null : current));
    if (next !== page || value !== selection) window.scrollTo({ top: 0, behavior: "instant" });
  }

  function handleSaveDisplayName(raw: string): string | null {
    const saved = saveDisplayName(raw);
    if (!saved) return null;
    setDisplayNameState(saved);
    return saved;
  }

  function setTheme(value: Theme) {
    setThemeState(value);
    try {
      localStorage.setItem(storageKey, value);
    } catch {
      toast("Theme applied. Browser storage is unavailable.");
    }
  }

  async function receiveStock(payload: ReceiveStockRequest) {
    await api.receiveStock(payload);
    close();
    await refreshAll(false);
    toast("Stock receipt recorded in operational ledger");
  }

  async function addDraftForPair(facilityId: string, medicineId: string, draftUnits?: number) {
    try {
      await api.createProcurementDraft({
        facility_id: facilityId,
        medicine_id: medicineId,
        draft_units: draftUnits,
      });
      await refreshAll(false);
      toast("Procurement draft added");
    } catch (err) {
      toast(
        err instanceof ApiClientError ? err.message : "Could not add procurement draft.",
      );
    }
  }

  async function editDraft(draftId: number, units: number) {
    try {
      await api.updateProcurementDraft(draftId, units);
      await refreshAll(false);
      toast("Procurement draft updated");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to update draft.");
    }
  }

  async function removeDraft(draftId: number) {
    try {
      await api.discardProcurementDraft(draftId);
      await refreshAll(false);
      toast("Draft discarded");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to discard draft.");
    }
  }

  async function submitDrafts(draftIds: number[]) {
    try {
      const res = await api.submitProcurementDrafts({
        draft_ids: draftIds,
        authorised_by: operatorName,
        confirm_submit: true,
      });
      await refreshAll(false);
      toast(`Submitted ${res.submitted_count} draft order(s)`);
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to submit drafts.");
    }
  }

  async function reviewBatch(batchId: number) {
    try {
      const res = await api.reviewExpiryBatch(batchId, {
        reviewed_by: operatorName,
        notes: "Reviewed in Expiry Intelligence workspace",
      });
      await refreshAll(false);
      toast(res.message);
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to mark batch reviewed.");
    }
  }

  useEffect(() => {
    if (!message) return;
    const timer = window.setTimeout(() => setMessage(null), 3700);
    return () => window.clearTimeout(timer);
  }, [message]);

  useEffect(() => {
    const route = () => {
      setPage(hashPage());
      setSelection(undefined);
      setOverlay(null);
      window.scrollTo(0, 0);
    };
    const shortcut = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k" && !event.repeat) {
        event.preventDefault();
        setOverlay((current) => (current?.type === "search" ? null : { type: "search" }));
      }
    };
    window.addEventListener("hashchange", route);
    window.addEventListener("keydown", shortcut);
    return () => {
      window.removeEventListener("hashchange", route);
      window.removeEventListener("keydown", shortcut);
    };
  }, []);

  useEffect(() => {
    if (
      !ready ||
      intro ||
      !contentRef.current ||
      motion.reduced ||
      !("IntersectionObserver" in window)
    )
      return;
    const panels = Array.from(contentRef.current.querySelectorAll<HTMLElement>(".panel"));
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            entry.target.classList.add("revealed");
            observer.unobserve(entry.target);
          }
        }
      },
      { threshold: 0.08 },
    );
    panels.forEach((panel, index) => {
      panel.style.setProperty("--enter", `${(index % 4) * 45}ms`);
      panel.classList.add("can-reveal");
      observer.observe(panel);
    });
    return () => observer.disconnect();
  }, [page, selection, ready, intro, motion.reduced, dataVersion]);

  useEffect(() => {
    if (motion.reduced) return;
    let frame = 0;
    const update = () => {
      if (!frame)
        frame = requestAnimationFrame(() => {
          frame = 0;
          if (!ambientRef.current) return;
          const max = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
          ambientRef.current.style.setProperty(
            "--scroll-shift",
            `${(window.scrollY / max).toFixed(4)}`,
          );
        });
    };
    update();
    window.addEventListener("scroll", update, { passive: true });
    return () => {
      window.removeEventListener("scroll", update);
      cancelAnimationFrame(frame);
    };
  }, [motion.reduced]);

  function resetTilt(element: HTMLElement | null) {
    if (!element) return;
    element.style.setProperty("--rx", "0deg");
    element.style.setProperty("--ry", "0deg");
  }
  function setTiltTarget(event: ReactPointerEvent<HTMLElement>) {
    if (motion.reduced || !motion.fine || event.pointerType !== "mouse") return;
    const target = (event.target as HTMLElement).closest<HTMLElement>("[data-tilt]");
    if (!target || pointerTarget.current?.element === target) return;
    resetTilt(pointerTarget.current?.element ?? null);
    pointerTarget.current = { element: target, rect: target.getBoundingClientRect(), x: 0, y: 0 };
  }
  function updateTilt(event: ReactPointerEvent<HTMLElement>) {
    const active = pointerTarget.current;
    if (!active || event.pointerType !== "mouse") return;
    active.x = (event.clientX - active.rect.left) / active.rect.width - 0.5;
    active.y = (event.clientY - active.rect.top) / active.rect.height - 0.5;
    if (!pointerFrame.current)
      pointerFrame.current = requestAnimationFrame(() => {
        pointerFrame.current = 0;
        const item = pointerTarget.current;
        if (!item) return;
        item.element.style.setProperty("--rx", `${(-item.y * 4.5).toFixed(2)}deg`);
        item.element.style.setProperty("--ry", `${(item.x * 5.2).toFixed(2)}deg`);
      });
  }
  function clearTilt(event: ReactPointerEvent<HTMLElement>) {
    const active = pointerTarget.current;
    if (!active || active.element.contains(event.relatedTarget as Node | null)) return;
    cancelAnimationFrame(pointerFrame.current);
    pointerFrame.current = 0;
    resetTilt(active.element);
    pointerTarget.current = null;
  }
  useEffect(
    () => () => {
      cancelAnimationFrame(pointerFrame.current);
    },
    [],
  );

  const selectedMedicine =
    overlay && overlay.type === "medicine" ? medicines.find((m) => m.id === overlay.id) : undefined;

  return (
    <div className="app" data-theme={theme}>
      <div ref={ambientRef} className="ambient" aria-hidden="true" />
      <aside
        className={`dock${pinned ? " pinned" : ""}${hoverDismissed ? " hover-dismissed" : ""}`}
        inert={!ready || intro || displayName === null}
        onMouseLeave={() => setHoverDismissed(false)}
      >
        <Navigation
          active={page}
          theme={theme}
          go={go}
          pinned={pinned}
          toggle={() => {
            if (pinned) setHoverDismissed(true);
            setPinned(!pinned);
          }}
        />
      </aside>
      <div className={`shell${pinned ? " dock-pinned" : ""}`} inert={intro || displayName === null}>
        <Header
          key={page}
          page={page}
          theme={theme}
          setTheme={setTheme}
          open={(type) => setOverlay({ type })}
          go={go}
          freshness={freshness}
          loadError={coreError}
          readOnlyMode={Boolean(settingsInfo?.read_only_mode)}
          demoMode={demoMode}
          snapshotDate={snapshotStatus?.snapshot_date}
          liveUpdates={liveUpdates}
          read={read}
          preferences={preferences}
          markRead={(ids) => setRead((prev) => [...new Set([...prev, ...ids])])}
          displayName={displayName}
        />
        <main
          id="main-content"
          className="workspace"
          tabIndex={-1}
          ref={contentRef}
          key={`${page}-${intro ? "preload" : "active"}`}
          onPointerOver={setTiltTarget}
          onPointerMove={updateTilt}
          onPointerOut={clearTilt}
        >
          {demoMode && (
            <div className="mode-banner" role="status">
              <div>
                <span className="badge tone-medium">
                  <i /> DEMO MODE — SIMULATED DATA
                </span>
                <span>
                  — SIMULATED DATA · All 8 views and actions run locally in memory ({snapshotStatus?.snapshot_date ?? todayIsoDate()}).
                </span>
              </div>
              <div className="panel-actions">
                <button
                  className="text-button"
                  onClick={() => {
                    resetDemoStore();
                    void refreshAll(true);
                  }}
                >
                  Reset demo
                </button>
                {CAN_USE_LIVE_API && (
                  <button className="text-button" onClick={() => void toggleDemoMode(false)}>
                    Try Live API
                  </button>
                )}
              </div>
            </div>
          )}
          <WorkspaceBoundary onError={markReady}>
            <Suspense fallback={<Skeleton page={page} />}>
              <Pages
                page={page}
                selection={selection}
                ready={markReady}
                coreLoading={coreLoading}
                coreError={coreError}
                demoMode={demoMode}
                canUseLiveApi={CAN_USE_LIVE_API}
                setDemoMode={(enabled) => void toggleDemoMode(enabled)}
                overview={overview}
                snapshotStatus={snapshotStatus}
                facilities={facilities}
                medicines={medicines}
                suppliers={suppliers}
                drafts={drafts}
                activityLogs={activityLogs}
                settingsInfo={settingsInfo}
                liveUpdates={liveUpdates}
                dataVersion={dataVersion}
                read={read}
                preferences={preferences}
                theme={theme}
                displayName={displayName}
                updateDisplayName={handleSaveDisplayName}
                freshness={freshness}
                go={go}
                openMedicine={openMedicine}
                addInventory={() => setOverlay({ type: "receive" })}
                openExplanation={(forecast) => setOverlay({ type: "explain", forecast })}
                openActivity={() => setOverlay({ type: "activity" })}
                confirm={confirm}
                addDraftForPair={addDraftForPair}
                editDraft={editDraft}
                removeDraft={removeDraft}
                submitDrafts={submitDrafts}
                reviewBatch={reviewBatch}
                setTheme={setTheme}
                setPreference={(id, value) => setPreferences((p) => ({ ...p, [id]: value }))}
                refresh={() => void refreshAll(true)}
                refreshSilent={() => refreshAll(false)}
                toast={toast}
              />
            </Suspense>
          </WorkspaceBoundary>
        </main>
        <footer className="footer">
          <span>
            <i /> STOCK SENSE <b>/</b> MEDICINE SUPPLY INTELLIGENCE
          </span>
          <span>
            {demoMode
              ? `Demo simulation (${snapshotStatus?.snapshot_date ?? todayIsoDate()})`
              : snapshotStatus?.snapshot_date
                ? `Operational snapshot ${snapshotStatus.snapshot_date}${settingsInfo?.read_only_mode ? " · Read-only verification" : ""}`
                : coreError
                  ? "Backend snapshot unavailable"
                  : "Loading operational snapshot..."}
            {" · "}© {new Date().getFullYear()} Anuj Ugale
          </span>
        </footer>
      </div>
      {overlay?.type === "navigation" && (
        <Modal
          key="navigation"
          title="Stock Sense"
          eyebrow="WORKSPACE"
          variant="mobile-drawer"
          close={close}
        >
          <Navigation mobile active={page} theme={theme} go={go} />
          <div className="mobile-utilities">
            <button
              onClick={() => {
                close();
                setOverlay({ type: "profile" });
              }}
            >
              <span className="avatar">{operatorInitials}</span>
              <span>
                <b>{operatorName}</b>
                <small>Supply operations</small>
              </span>
              <Icon name="chevron" size={15} />
            </button>
            <button
              onClick={() => {
                close();
                go("settings");
              }}
            >
              <span className="glyph">
                <Icon name="settings" size={16} />
              </span>
              <span>
                <b>Appearance &amp; settings</b>
                <small>{themes.find((item) => item.id === theme)?.label}</small>
              </span>
              <Icon name="chevron" size={15} />
            </button>
          </div>
        </Modal>
      )}
      {overlay?.type === "search" && (
        <Search
          key="search"
          medicines={medicines}
          unavailable={Boolean(coreError)}
          close={close}
          go={go}
          openMedicine={openMedicine}
        />
      )}
      {overlay?.type === "medicine" && selectedMedicine && (
        <MedicineDetail
          key={selectedMedicine.id}
          medicine={selectedMedicine}
          close={close}
          go={go}
          addDraftForPair={addDraftForPair}
          hasDraft={drafts.some((d) => d.status === "draft" && d.medicine_id === selectedMedicine.id)}
        />
      )}
      {overlay?.type === "receive" && (
        <ReceiveStock
          key="receive"
          facilities={facilities}
          medicines={medicines}
          referenceDate={snapshotStatus?.snapshot_date ?? overview?.reference_date ?? todayIsoDate()}
          operatorName={operatorName}
          close={close}
          receive={receiveStock}
        />
      )}
      {overlay?.type === "explain" && (
        <Explanation key="explain" forecast={overlay.forecast} close={close} />
      )}
      {overlay?.type === "confirm" && (
        <Modal key="confirm" title={overlay.title} eyebrow="HUMAN AUTHORIZATION" close={close}>
          <p className="muted">{overlay.copy}</p>
          <div className="modal-actions">
            <Action onClick={close} disabled={confirmBusy}>
              Cancel
            </Action>
            <Action
              primary
              icon="check"
              disabled={confirmBusy}
              onClick={async () => {
                setConfirmBusy(true);
                try {
                  await overlay.run();
                } finally {
                  setConfirmBusy(false);
                  close();
                }
              }}
            >
              {confirmBusy ? "Working..." : "Confirm action"}
            </Action>
          </div>
        </Modal>
      )}
      {overlay?.type === "profile" && (
        <ProfileModal
          key={`profile-${displayName ?? ""}`}
          operatorName={operatorName}
          initials={operatorInitials}
          initialValue={displayName ?? ""}
          onSave={(val) => {
            const saved = handleSaveDisplayName(val);
            if (saved) {
              toast("Display name updated");
              close();
            }
            return saved;
          }}
          openSettings={() => {
            close();
            go("settings");
          }}
          close={close}
        />
      )}
      {overlay?.type === "activity" && (
        <Modal
          key="activity"
          title="Workspace activity"
          eyebrow="OPERATIONAL AUDIT LOG"
          variant="side-modal"
          close={close}
        >
          <div className="activity-list">
            {activityLogs.length ? (
              activityLogs.map((a) => (
                <div className="activity" key={a.id}>
                  <i />
                  <div>
                    <b>{a.title}</b>
                    <small>{a.detail}</small>
                  </div>
                  <time>{formatDateTime(a.created_at)}</time>
                </div>
              ))
            ) : (
              <p className="muted" role={coreError ? "status" : undefined}>
                {coreError
                  ? "Activity data is unavailable until the backend reconnects."
                  : "No activity entries recorded yet."}
              </p>
            )}
          </div>
          <div className="modal-actions">
            <Action
              onClick={() => {
                close();
                go("reports");
              }}
              icon="arrow"
            >
              Open reports
            </Action>
          </div>
        </Modal>
      )}
      <div className="toast-region" role="status">
        {message && (
          <div className="toast" key={message.id}>
            <span className="glyph">
              <Icon name="check" size={15} />
            </span>
            {message.text}
            <button
              className="icon-button"
              onClick={() => setMessage(null)}
              aria-label="Dismiss notification"
            >
              <Icon name="close" size={15} />
            </button>
          </div>
        )}
      </div>
      {!intro && displayName === null && (
        <WelcomePrompt theme={theme} onSave={handleSaveDisplayName} />
      )}
      {intro && <Intro ready={ready} theme={theme} onComplete={() => setIntro(false)} />}
    </div>
  );
}
