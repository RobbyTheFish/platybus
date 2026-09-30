import type { KpiSpec } from "../api/types";
import { LOCALE } from "../lib/format";

/** Format a KPI value according to the widget's `format`, `currency` and `decimals`. */
export function formatKpi(value: number, spec: Pick<KpiSpec, "format" | "currency" | "decimals">): string {
  const digits =
    spec.decimals === null || spec.decimals === undefined
      ? {}
      : { minimumFractionDigits: spec.decimals, maximumFractionDigits: spec.decimals };
  const big = Math.abs(value) >= 1_000_000;
  const locale = LOCALE;
  switch (spec.format) {
    case "currency":
      return new Intl.NumberFormat(locale, {
        style: "currency",
        currency: spec.currency || "USD",
        notation: big ? "compact" : "standard",
        maximumFractionDigits: big ? 1 : 2,
        ...digits,
      }).format(value);
    case "percent":
      return new Intl.NumberFormat(locale, {
        style: "percent",
        maximumFractionDigits: 1,
        ...digits,
      }).format(value);
    default:
      return new Intl.NumberFormat(locale, {
        notation: big ? "compact" : "standard",
        maximumFractionDigits: big ? 1 : Number.isInteger(value) ? 0 : 2,
        ...digits,
      }).format(value);
  }
}
