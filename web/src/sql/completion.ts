/** Catalog-aware SQL completion items (pure; Monaco adapter lives in SqlEditor). */
import type { TableDetail } from "../api/types";

export type CompletionKind = "keyword" | "schema" | "table" | "column" | "function";

export interface CompletionEntry {
  label: string;
  kind: CompletionKind;
  detail?: string;
  insertText?: string;
}

export const SQL_KEYWORDS = [
  "SELECT", "FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT", "OFFSET", "JOIN",
  "LEFT JOIN", "INNER JOIN", "FULL JOIN", "CROSS JOIN", "ON", "USING", "AS", "AND", "OR",
  "NOT", "IN", "IS NULL", "IS NOT NULL", "BETWEEN", "LIKE", "ILIKE", "CASE", "WHEN", "THEN",
  "ELSE", "END", "DISTINCT", "UNION ALL", "WITH", "QUALIFY", "WINDOW", "OVER", "PARTITION BY",
  "DESC", "ASC", "NULLS LAST", "CREATE TABLE", "INSERT INTO", "VALUES", "DESCRIBE", "SUMMARIZE",
  "AT (VERSION => ", "EXPLAIN",
];

export const SQL_FUNCTIONS = [
  "count", "sum", "avg", "min", "max", "coalesce", "date_trunc", "strftime", "cast",
  "round", "lower", "upper", "length", "current_date", "now", "extract", "row_number",
  "rank", "lag", "lead", "string_agg", "list", "approx_count_distinct", "median", "quantile_cont",
];

/** Identifier chain right before the cursor, e.g. `marts.orders.` → ["marts", "orders"]. */
export function qualifierBefore(textBeforeCursor: string): string[] | null {
  const match = /((?:[A-Za-z_][\w]*|"[^"]+")\.)+[A-Za-z_]?\w*$/.exec(textBeforeCursor);
  if (!match) return null;
  const chain = match[0].split(".");
  chain.pop(); // the partial word being typed
  return chain.map((part) => part.replace(/^"|"$/g, ""));
}

function unique(entries: CompletionEntry[]): CompletionEntry[] {
  const seen = new Set<string>();
  return entries.filter((e) => {
    const key = `${e.kind}:${e.label}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/**
 * Suggestions for the cursor position. After `schema.` only that schema's tables are
 * offered; after `table.` (or `schema.table.`) only its columns.
 */
export function completionEntries(tables: TableDetail[], textBeforeCursor: string): CompletionEntry[] {
  const qualifier = qualifierBefore(textBeforeCursor);
  if (qualifier && qualifier.length > 0) {
    const [first, second] = qualifier;
    if (qualifier.length === 1) {
      const inSchema = tables.filter((t) => t.schema === first);
      const columnsOf = tables.filter((t) => t.name === first);
      return unique([
        ...inSchema.map((t) => ({ label: t.name, kind: "table" as const, detail: `${t.kind} in ${t.schema}` })),
        ...columnsOf.flatMap((t) =>
          t.columns.map((c) => ({ label: c.name, kind: "column" as const, detail: `${c.type} · ${t.schema}.${t.name}` })),
        ),
      ]);
    }
    const table = tables.find((t) => t.schema === first && t.name === second);
    return table
      ? table.columns.map((c) => ({ label: c.name, kind: "column" as const, detail: c.type }))
      : [];
  }
  const schemas = [...new Set(tables.map((t) => t.schema))];
  return unique([
    ...schemas.map((s) => ({ label: s, kind: "schema" as const, detail: "schema" })),
    ...tables.map((t) => ({
      label: `${t.schema}.${t.name}`,
      kind: "table" as const,
      detail: `${t.kind}${t.row_count !== null ? ` · ${t.row_count} rows` : ""}`,
    })),
    ...tables.flatMap((t) =>
      t.columns.map((c) => ({ label: c.name, kind: "column" as const, detail: `${c.type} · ${t.schema}.${t.name}` })),
    ),
    ...SQL_KEYWORDS.map((k) => ({ label: k, kind: "keyword" as const })),
    ...SQL_FUNCTIONS.map((f) => ({ label: f, kind: "function" as const, insertText: `${f}(` })),
  ]);
}
