import type { FilterValues } from "../api/hooks/dashboards";
import type { DateRange, FilterInput, FilterSpec } from "../api/types";

export const DATERANGE_PRESETS = [
  { value: "all_time", label: "All time" },
  { value: "today", label: "Today" },
  { value: "last_7_days", label: "Last 7 days" },
  { value: "last_30_days", label: "Last 30 days" },
  { value: "last_90_days", label: "Last 90 days" },
  { value: "last_365_days", label: "Last 365 days" },
  { value: "this_month", label: "This month" },
  { value: "this_year", label: "This year" },
] as const;

export function isDateRange(value: unknown): value is DateRange {
  return (
    typeof value === "object" &&
    value !== null &&
    "from" in value &&
    "to" in value &&
    typeof (value as DateRange).from === "string"
  );
}

/** URL value → filter value. Date ranges are `YYYY-MM-DD..YYYY-MM-DD` or a preset. */
export function decodeFilter(spec: FilterSpec, raw: string): FilterInput {
  if (spec.type === "daterange") {
    const [from, to] = raw.split("..");
    if (from && to) return { from, to };
    return raw || "all_time";
  }
  if (raw === "") return null;
  if (spec.type === "number") {
    const n = Number(raw);
    return Number.isNaN(n) ? raw : n;
  }
  return raw;
}

export function encodeFilter(value: FilterInput): string {
  if (value === null || value === undefined) return "";
  if (isDateRange(value)) return `${value.from}..${value.to}`;
  return String(value);
}

/** Filter values explicitly set in the URL (others use the server-side default). */
export function filtersFromParams(specs: FilterSpec[], params: URLSearchParams): FilterValues {
  const values: FilterValues = {};
  for (const spec of specs) {
    const raw = params.get(spec.name);
    if (raw !== null) values[spec.name] = decodeFilter(spec, raw);
  }
  return values;
}

/** Value to show in a filter control: explicit value, else the spec default. */
export function effectiveValue(spec: FilterSpec, values: FilterValues): FilterInput {
  if (spec.name in values) return values[spec.name] ?? null;
  const fallback = spec.default ?? null;
  if (spec.type === "daterange" && fallback === null) return "all_time";
  return fallback;
}
