import type { KpiSpec, TabularResult } from "../../api/types";
import { formatCell, LOCALE } from "../../lib/format";
import { formatKpi } from "../kpiFormat";

function toNumber(value: unknown): number | null {
  if (typeof value === "number") return value;
  if (typeof value === "string" && value.trim() !== "" && !Number.isNaN(Number(value))) {
    return Number(value);
  }
  return null;
}

export function KpiWidget({ spec, result }: { spec: KpiSpec; result: TabularResult }) {
  const row = result.rows[0];
  const raw = row?.[0] ?? null;
  const value = toNumber(raw);
  const compare = result.columns.length > 1 ? toNumber(row?.[1] ?? null) : null;
  const text =
    raw === null ? "—" : value === null ? formatCell(raw) : formatKpi(value, spec);

  let delta: number | null = null;
  if (value !== null && compare !== null && compare !== 0) {
    delta = (value - compare) / Math.abs(compare);
  }
  const deltaLabel =
    delta === null
      ? null
      : new Intl.NumberFormat(LOCALE, {
          style: "percent",
          maximumFractionDigits: 1,
          signDisplay: "exceptZero",
        }).format(delta);
  const trend = delta === null ? null : delta > 0 ? "up" : delta < 0 ? "down" : "flat";

  return (
    <div className="kpi">
      <div className="kpi-value" data-testid="kpi-value">
        {spec.prefix ? <span className="kpi-affix">{spec.prefix}</span> : null}
        {text}
        {spec.suffix ? <span className="kpi-affix">{spec.suffix}</span> : null}
      </div>
      {deltaLabel && trend ? (
        <div className={`kpi-delta kpi-${trend}`}>
          <span aria-hidden="true">{trend === "up" ? "▲" : trend === "down" ? "▼" : "■"}</span>{" "}
          {deltaLabel}{" "}
          <span className="muted">
            vs {formatKpi(compare ?? 0, spec)}
          </span>
        </div>
      ) : null}
    </div>
  );
}
