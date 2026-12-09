import { useId, useMemo, useState } from "react";
import type { ConsumptionPoint, ForecastPoint, ForecastStatus } from "./api/types";
import { Action } from "./ui";
import { formatDate, formatNumber } from "./workspace";

export const historyWindows = [7, 30, 90] as const;
export type WindowDays = (typeof historyWindows)[number];

const W = 800,
  H = 232,
  L = 0,
  R = 800,
  T = 9,
  B = 220;

type PlotPoint = {
  kind: "actual" | "projected";
  date: string;
  value: number;
  lower?: number | null;
  upper?: number | null;
  eligible?: boolean;
  x: number;
  y: number;
};

function curve(points: PlotPoint[]) {
  return points
    .map((p, i) => {
      if (!i) return `M${p.x},${p.y}`;
      const a = points[i - 1];
      const mid = (a.x + p.x) / 2;
      return `C${mid},${a.y} ${mid},${p.y} ${p.x},${p.y}`;
    })
    .join(" ");
}

function buildPlot(historicalSeries: ConsumptionPoint[], forecastSeries: ForecastPoint[]) {
  if (!historicalSeries.length) {
    return null;
  }
  const histCount = historicalSeries.length;
  const fcCount = forecastSeries.length;
  const dividerX = fcCount > 0 ? 0.72 * W : W;

  const rawHist = historicalSeries.map((pt, idx) => ({
    kind: "actual" as const,
    date: pt.date,
    value: pt.units_dispensed,
    eligible: pt.is_eligible_baseline_obs,
    x:
      histCount === 1
        ? dividerX
        : L + (idx / Math.max(1, histCount - 1)) * (dividerX - L),
  }));

  const rawProj = forecastSeries.map((pt, idx) => ({
    kind: "projected" as const,
    date: pt.date,
    value: Math.round(pt.predicted_units),
    lower: pt.lower_bound,
    upper: pt.upper_bound,
    x: dividerX + ((idx + 1) / Math.max(1, fcCount)) * (W - dividerX),
  }));

  const peak = Math.max(
    ...rawHist.map((p) => p.value),
    ...rawProj.map((p) => p.value),
    1,
  );
  const step =
    peak > 1000
      ? 400
      : peak > 280
        ? 100
        : peak > 100
          ? 50
          : peak > 25
            ? 10
            : Math.max(1, Math.ceil(peak / 4));
  const max = Math.ceil(peak / step) * step;

  const toPoint = <T extends { value: number; x: number }>(item: T): T & { y: number } => ({
    ...item,
    y: B - (item.value / max) * (B - T),
  });

  const history = rawHist.map(toPoint);
  const projected = rawProj.map(toPoint);

  const labelIndices = [
    0,
    Math.floor((history.length - 1) / 3),
    Math.floor(((history.length - 1) * 2) / 3),
    history.length - 1,
  ];
  const uniqueHistLabels = [...new Set(labelIndices)]
    .map((idx) => history[idx])
    .filter(Boolean);

  return { history, projected, max, dividerX, uniqueHistLabels };
}

export default function Chart({
  historicalSeries,
  forecastSeries,
  horizonDays = 7,
  status,
  loading,
  error,
  onRetry,
}: {
  historicalSeries: ConsumptionPoint[];
  forecastSeries: ForecastPoint[];
  horizonDays?: number;
  status?: ForecastStatus;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
}) {
  const id = useId();
  const plot = useMemo(
    () => buildPlot(historicalSeries, forecastSeries),
    [historicalSeries, forecastSeries],
  );
  const [historical, setHistorical] = useState(true);
  const [forecast, setForecast] = useState(true);
  const [index, setIndex] = useState<number | null>(null);

  if (loading && !plot) {
    return (
      <div className="chart-empty" style={{ minHeight: 232 }}>
        Loading operational consumption &amp; baseline projection...
      </div>
    );
  }

  if (error) {
    return (
      <div className="chart-empty" style={{ minHeight: 232, flexDirection: "column", gap: 10 }}>
        <span>{error}</span>
        {onRetry && <Action onClick={onRetry}>Retry</Action>}
      </div>
    );
  }

  if (!plot) {
    return (
      <div className="chart-empty" style={{ minHeight: 232 }}>
        No operational daily consumption records found for this scope.
      </div>
    );
  }

  const { history, projected, max, dividerX, uniqueHistLabels } = plot;
  const lastHist = history.at(-1)!;
  const predictions = projected.length ? [lastHist, ...projected] : [];
  const visible = [...(historical ? history : []), ...(forecast ? projected : [])];
  const current = index === null ? undefined : visible[index];

  const area = (points: PlotPoint[]) =>
    points.length ? `${curve(points)} L${points.at(-1)!.x},${B} L${points[0].x},${B}Z` : "";

  const endProj = projected.at(-1);

  return (
    <div className="chart">
      <div className="chart-layout">
        <div className="chart-axis" aria-hidden="true">
          {[max, max * 0.75, max * 0.5, max * 0.25, 0].map((value) => (
            <span key={value}>
              {value >= 1000 ? `${+(value / 1000).toFixed(1)}k` : Math.round(value)}
            </span>
          ))}
        </div>
        <div
          className="chart-plot"
          tabIndex={0}
          role="group"
          aria-label="Consumption chart. Use the arrow keys to inspect dates and units."
          style={{ touchAction: "pan-y" }}
          onKeyDown={(event) => {
            if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
              event.preventDefault();
              setIndex((i) =>
                Math.max(
                  0,
                  Math.min(visible.length - 1, (i ?? 0) + (event.key === "ArrowRight" ? 1 : -1)),
                ),
              );
            } else if (event.key === "Escape") {
              event.stopPropagation();
              setIndex(null);
            }
          }}
          onFocus={() => setIndex((i) => i ?? 0)}
          onBlur={() => setIndex(null)}
          onPointerDown={(event) => {
            if (!visible.length) return;
            const rect = event.currentTarget.getBoundingClientRect();
            const x = ((event.clientX - rect.left) / rect.width) * W;
            setIndex(
              visible.reduce(
                (best, p, i) =>
                  !visible[best] || Math.abs(p.x - x) < Math.abs(visible[best].x - x) ? i : best,
                0,
              ),
            );
          }}
          onPointerMove={(event) => {
            if (!visible.length) return;
            const rect = event.currentTarget.getBoundingClientRect();
            const x = ((event.clientX - rect.left) / rect.width) * W;
            setIndex(
              visible.reduce(
                (best, p, i) =>
                  !visible[best] || Math.abs(p.x - x) < Math.abs(visible[best].x - x) ? i : best,
                0,
              ),
            );
          }}
          onPointerLeave={() => setIndex(null)}
        >
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
            <defs>
              <linearGradient id={`${id}-fill`} x2="0" y2="1">
                <stop stopColor="var(--accent)" stopOpacity=".24" />
                <stop offset="1" stopColor="var(--accent)" stopOpacity="0" />
              </linearGradient>
              <linearGradient id={`${id}-future`} x2="0" y2="1">
                <stop stopColor="var(--accent)" stopOpacity=".10" />
                <stop offset="1" stopColor="var(--accent)" stopOpacity=".01" />
              </linearGradient>
            </defs>
            {projected.length > 0 && (
              <rect x={dividerX} y={T} width={W - dividerX} height={B - T} fill={`url(#${id}-future)`} />
            )}
            {[0, 0.25, 0.5, 0.75, 1].map((t) => (
              <line
                key={t}
                x1={L}
                x2={R}
                y1={T + (B - T) * t}
                y2={T + (B - T) * t}
                className="chart-gridline"
              />
            ))}
            <line x1={dividerX} x2={dividerX} y1={T} y2={B} className="chart-divider" />
            {historical && history.length > 0 && (
              <g key={`h-${history[0].date}-${history.length}`}>
                <path fill={`url(#${id}-fill)`} d={area(history)} />
                <path className="trace" pathLength={1} d={curve(history)} />
              </g>
            )}
            {forecast && predictions.length > 1 && (
              <g key={`p-${predictions[1].date}-${predictions.length}`} className="future-series">
                <path fill={`url(#${id}-future)`} d={area(predictions)} />
                <path className="trace forecast-trace" d={curve(predictions)} />
              </g>
            )}
            {current && (
              <line className="chart-cursor" x1={current.x} x2={current.x} y1={T} y2={B} />
            )}
          </svg>
          {current && (
            <>
              <i
                className="chart-marker"
                style={{ left: `${(current.x / W) * 100}%`, top: `${(current.y / H) * 100}%` }}
              />
              <div
                className="chart-tooltip"
                style={{
                  left: `clamp(72px, ${(current.x / W) * 100}%, calc(100% - 72px))`,
                  top: `${(current.y / H) * 100}%`,
                }}
              >
                <span>
                  {formatDate(current.date)} ·{" "}
                  {current.kind === "projected"
                    ? "Baseline est."
                    : current.eligible === false
                      ? "Excluded"
                      : "Dispensed"}
                </span>
                <b>{formatNumber(current.value)} units</b>
              </div>
            </>
          )}
          {!visible.length && <div className="chart-empty">Select a series to display</div>}
          <span className="sr-only" aria-live="polite">
            {current
              ? `${formatDate(current.date)}, ${current.value} ${current.kind === "projected" ? "estimated" : "dispensed"} units`
              : ""}
          </span>
        </div>
        <div className="chart-dates">
          {uniqueHistLabels.map((pt, idx) => (
            <span
              key={pt.date}
              className={idx === uniqueHistLabels.length - 1 ? "today" : undefined}
              style={{ left: `${(pt.x / W) * 100}%` }}
            >
              {formatDate(pt.date)}
            </span>
          ))}
          {endProj && (
            <span style={{ left: `${(endProj.x / W) * 100}%` }}>{formatDate(endProj.date)}</span>
          )}
        </div>
      </div>
      <div className="chart-legend">
        <button
          aria-pressed={historical}
          onClick={() => {
            setHistorical(!historical);
            setIndex(null);
          }}
        >
          <i /> Operational dispensed
        </button>
        <button
          aria-pressed={forecast}
          disabled={!projected.length}
          onClick={() => {
            setForecast(!forecast);
            setIndex(null);
          }}
        >
          <i />{" "}
          {status === "insufficient_evidence"
            ? "Baseline unavailable (insufficient evidence)"
            : `${horizonDays}-day baseline projection`}
        </button>
      </div>
      <details className="chart-data-alternative">
        <summary>View chart data as a table</summary>
        <div
          className="chart-data-scroll table-scroll"
          tabIndex={0}
          role="region"
          aria-label="Consumption and baseline forecast data"
        >
          <table>
            <caption className="sr-only">
              Historical consumption observations and baseline forecast values.
            </caption>
            <thead>
              <tr>
                <th scope="col">Date</th>
                <th scope="col">Series</th>
                <th scope="col">Units</th>
                <th scope="col">Eligibility / range</th>
              </tr>
            </thead>
            <tbody>
              {historicalSeries.map((point) => (
                <tr key={`actual-${point.date}`}>
                  <td>{formatDate(point.date)}</td>
                  <td>Operational dispensed</td>
                  <td>{formatNumber(point.units_dispensed)}</td>
                  <td>
                    {point.is_eligible_baseline_obs
                      ? "Eligible"
                      : (point.exclusion_reason?.replace(/_/g, " ") ?? "Excluded")}
                  </td>
                </tr>
              ))}
              {forecastSeries.map((point) => (
                <tr key={`forecast-${point.date}`}>
                  <td>{formatDate(point.date)}</td>
                  <td>Baseline forecast</td>
                  <td>{formatNumber(Math.round(point.predicted_units))}</td>
                  <td>
                    {point.lower_bound === null || point.upper_bound === null
                      ? "Range unavailable"
                      : `${formatNumber(Math.round(point.lower_bound))} - ${formatNumber(Math.round(point.upper_bound))}`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
