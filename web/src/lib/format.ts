import type { JsonValue } from "../api/types";

/** UI locale: the browser language (explicit, so formatting does not depend on the OS). */
export const LOCALE: string =
  typeof navigator !== "undefined" && navigator.language ? navigator.language : "en-US";

const NUMERIC_TYPE = /^(TINYINT|SMALLINT|INTEGER|BIGINT|HUGEINT|UTINYINT|USMALLINT|UINTEGER|UBIGINT|UHUGEINT|FLOAT|DOUBLE|REAL|DECIMAL|NUMERIC|INT)/i;
const TEMPORAL_TYPE = /^(DATE|TIMESTAMP|TIME)/i;

export function isNumericType(type: string): boolean {
  return NUMERIC_TYPE.test(type.trim());
}

export function isTemporalType(type: string): boolean {
  return TEMPORAL_TYPE.test(type.trim());
}

export function isDateType(type: string): boolean {
  return /^(DATE|TIMESTAMP)/i.test(type.trim());
}

const integerFormat = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 0 });
const decimalFormat = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 4 });

export function formatNumber(value: number): string {
  return Number.isInteger(value) ? integerFormat.format(value) : decimalFormat.format(value);
}

/** Identifier-like column (`id`, `order_id`): numbers are shown without grouping. */
export function isIdColumn(name: string): boolean {
  return /(^|_)id$/i.test(name);
}

/** Display text for one result cell. */
export function formatCell(value: JsonValue, options: { grouping?: boolean } = {}): string {
  if (value === null) return "NULL";
  if (typeof value === "number") {
    return options.grouping === false ? String(value) : formatNumber(value);
  }
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

/** Compact axis label: 1.2K, 3.4M. */
export function formatCompact(value: number): string {
  return new Intl.NumberFormat(LOCALE, { notation: "compact", maximumFractionDigits: 1 }).format(
    value,
  );
}

export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(s < 10 ? 2 : 1)} s`;
  const m = Math.floor(s / 60);
  return `${m}m ${Math.round(s % 60)}s`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(LOCALE, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatRelative(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "—";
  const date = new Date(iso);
  const diff = (date.getTime() - now.getTime()) / 1000;
  if (Number.isNaN(diff)) return iso;
  const rtf = new Intl.RelativeTimeFormat(LOCALE, { numeric: "auto" });
  const abs = Math.abs(diff);
  if (abs < 60) return rtf.format(Math.round(diff), "second");
  if (abs < 3600) return rtf.format(Math.round(diff / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(diff / 3600), "hour");
  return rtf.format(Math.round(diff / 86400), "day");
}

/** Quote a SQL identifier: my table → "my table". */
export function quoteIdent(name: string): string {
  return `"${name.replace(/"/g, '""')}"`;
}
