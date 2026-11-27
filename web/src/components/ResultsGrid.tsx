import { useMemo, useState } from "react";

import type { ColumnInfo, JsonValue } from "../api/types";
import { formatCell, isIdColumn, isNumericType, LOCALE } from "../lib/format";

type SortState = { index: number; dir: "asc" | "desc" } | null;

function compare(a: JsonValue, b: JsonValue): number {
  if (a === b) return 0;
  if (a === null) return 1; // nulls last
  if (b === null) return -1;
  if (typeof a === "number" && typeof b === "number") return a - b;
  return String(a).localeCompare(String(b), LOCALE, { numeric: true });
}

export interface ResultsGridProps {
  columns: ColumnInfo[];
  rows: JsonValue[][];
  /** Rows per page; `null` renders every row (scrolls inside maxHeight). */
  pageSize?: number | null;
  showTypes?: boolean;
  maxHeight?: number | string;
  /** Accessible name of the table. */
  label?: string;
}

/** Sortable, paginated result table with column types. */
export function ResultsGrid({
  columns,
  rows,
  pageSize = 100,
  showTypes = true,
  maxHeight,
  label = "Query results",
}: ResultsGridProps) {
  const [sort, setSort] = useState<SortState>(null);
  const [page, setPage] = useState(0);

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const copy = [...rows];
    copy.sort((ra, rb) => {
      const c = compare(ra[sort.index] ?? null, rb[sort.index] ?? null);
      return sort.dir === "asc" ? c : -c;
    });
    return copy;
  }, [rows, sort]);

  const pages = pageSize ? Math.max(1, Math.ceil(sorted.length / pageSize)) : 1;
  const current = Math.min(page, pages - 1);
  const visible = pageSize ? sorted.slice(current * pageSize, (current + 1) * pageSize) : sorted;
  const numeric = columns.map((c) => isNumericType(c.type));
  const ids = columns.map((c) => isIdColumn(c.name));

  const toggleSort = (index: number) => {
    setPage(0);
    setSort((prev) => {
      if (!prev || prev.index !== index) return { index, dir: "asc" };
      if (prev.dir === "asc") return { index, dir: "desc" };
      return null;
    });
  };

  if (columns.length === 0) {
    return <p className="muted small">Statement executed; no result set.</p>;
  }

  return (
    <div className="grid-wrap">
      <div className="grid-scroll" style={{ maxHeight }}>
        <table className="data-grid" aria-label={label}>
          <thead>
            <tr>
              {columns.map((col, i) => {
                const active = sort?.index === i ? sort.dir : null;
                return (
                  <th
                    key={`${col.name}-${i}`}
                    scope="col"
                    className={numeric[i] ? "num" : undefined}
                    aria-sort={active === "asc" ? "ascending" : active === "desc" ? "descending" : "none"}
                  >
                    <button type="button" className="th-button" onClick={() => toggleSort(i)}>
                      <span className="th-name">{col.name}</span>
                      {active ? <span className="th-sort">{active === "asc" ? "▲" : "▼"}</span> : null}
                    </button>
                    {showTypes ? <span className="th-type">{col.type}</span> : null}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {visible.map((row, r) => (
              <tr key={r}>
                {columns.map((_, i) => {
                  const value = row[i] ?? null;
                  return (
                    <td
                      key={i}
                      className={[numeric[i] ? "num" : "", value === null ? "null" : ""]
                        .filter(Boolean)
                        .join(" ") || undefined}
                    >
                      {formatCell(value, { grouping: !ids[i] })}
                    </td>
                  );
                })}
              </tr>
            ))}
            {visible.length === 0 ? (
              <tr>
                <td colSpan={columns.length} className="muted empty-row">
                  No rows
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
      {pageSize && pages > 1 ? (
        <div className="pager">
          <span className="muted small">
            {current * pageSize + 1}–{Math.min((current + 1) * pageSize, sorted.length)} of{" "}
            {sorted.length}
          </span>
          <div className="pager-buttons">
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setPage(current - 1)}
              disabled={current === 0}
              aria-label="Previous page"
            >
              ‹
            </button>
            <span className="small">
              {current + 1} / {pages}
            </span>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setPage(current + 1)}
              disabled={current >= pages - 1}
              aria-label="Next page"
            >
              ›
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
