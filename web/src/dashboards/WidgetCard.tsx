import { useState } from "react";

import { useWidgetQuery, type FilterValues } from "../api/hooks/dashboards";
import type { DashboardWidget } from "../api/types";
import { Icon } from "../components/Icon";
import { ErrorState, Skeleton } from "../components/States";
import { formatMs } from "../lib/format";
import { placeholderHeight, renderWidget } from "./widgets";

export function WidgetCard({
  dashboardId,
  widget,
  filters,
  refreshMs,
}: {
  dashboardId: string;
  widget: DashboardWidget;
  filters: FilterValues;
  refreshMs: number | null;
}) {
  const [showSql, setShowSql] = useState(false);
  const query = useWidgetQuery(dashboardId, widget.id, filters, {
    enabled: widget.queryable,
    refreshMs,
  });
  const result = query.data;
  const spec = widget.spec;
  const bare = spec.type === "markdown" && !widget.title;

  let body;
  if (!widget.queryable) body = renderWidget(spec, undefined);
  else if (query.error) body = <ErrorState error={query.error} title="Query failed" compact />;
  else if (!result)
    body = <Skeleton height={placeholderHeight(spec.type, widget.height)} />;
  else body = renderWidget(spec, result);

  return (
    <section
      className={`widget w-${Math.min(12, Math.max(1, widget.width))} widget-${spec.type}${bare ? " widget-bare" : ""}`}
      aria-label={widget.title ?? widget.id}
      aria-busy={query.isFetching || undefined}
    >
      {bare ? null : (
        <header className="widget-head">
          <div className="widget-titles">
            {widget.title ? <h3 className="widget-title">{widget.title}</h3> : null}
            {widget.description ? <p className="widget-desc">{widget.description}</p> : null}
          </div>
          {widget.queryable ? (
            <div className="widget-meta">
              {query.isFetching && result ? <span className="spinner spinner-xs" aria-hidden /> : null}
              {result?.truncated ? (
                <span className="chip chip-warn" title="The engine row limit cut the result">
                  truncated
                </span>
              ) : null}
              {result ? (
                <span
                  className="widget-time"
                  title={result.cached ? "Served from cache" : "Fresh query"}
                >
                  {result.cached ? <Icon name="bolt" size={11} /> : null}
                  {formatMs(result.elapsed_ms)}
                </span>
              ) : null}
              <button
                type="button"
                className="btn btn-ghost btn-icon btn-xs"
                aria-label={showSql ? "Hide SQL" : "Show SQL"}
                aria-pressed={showSql}
                title="Show SQL"
                onClick={() => setShowSql((v) => !v)}
              >
                <Icon name="sql" size={13} />
              </button>
            </div>
          ) : null}
        </header>
      )}
      {showSql && widget.sql ? (
        <pre className="widget-sql">
          {widget.sql_file ? <span className="muted">-- {widget.sql_file}{"\n"}</span> : null}
          {widget.sql.trim()}
        </pre>
      ) : null}
      <div className="widget-body">{body}</div>
    </section>
  );
}
