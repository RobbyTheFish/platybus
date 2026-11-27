import { useCallback, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { useDashboard, useForceRefresh } from "../api/hooks/dashboards";
import { useProjectPath } from "../api/project";
import type { FilterInput } from "../api/types";
import { FilterBar } from "../dashboards/FilterBar";
import { encodeFilter, filtersFromParams } from "../dashboards/filters";
import { WidgetCard } from "../dashboards/WidgetCard";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { QueryState, Skeleton } from "../components/States";

export function DashboardView() {
  const path = useProjectPath();
  const { id = "" } = useParams();
  const dashboard = useDashboard(id);
  const [params, setParams] = useSearchParams();
  const forceRefresh = useForceRefresh(id);
  const [refreshing, setRefreshing] = useState(false);

  const specs = useMemo(() => dashboard.data?.filters ?? [], [dashboard.data]);
  const paramsKey = params.toString();
  // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed on the serialized params
  const values = useMemo(() => filtersFromParams(specs, params), [specs, paramsKey]);

  const setFilter = useCallback(
    (name: string, value: FilterInput) => {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.set(name, encodeFilter(value));
          return next;
        },
        { replace: true },
      );
    },
    [setParams],
  );

  const refresh = async () => {
    if (!dashboard.data) return;
    setRefreshing(true);
    try {
      const ids = dashboard.data.widgets.filter((w) => w.queryable).map((w) => w.id);
      await forceRefresh(ids, values);
    } finally {
      setRefreshing(false);
    }
  };

  const refreshMs = dashboard.data?.refresh_seconds ? dashboard.data.refresh_seconds * 1000 : null;

  return (
    <div className="page">
      <QueryState
        query={dashboard}
        skeleton={
          <div className="stack">
            <Skeleton height={22} width="30%" />
            <div className="dash-grid">
              {[3, 3, 3, 3, 6, 6].map((w, i) => (
                <div className={`widget w-${w}`} key={i}>
                  <Skeleton height={w === 3 ? 60 : 220} />
                </div>
              ))}
            </div>
          </div>
        }
      >
        {(dash) => (
          <>
            <PageHeader
              title={dash.title}
              subtitle={dash.description ?? undefined}
              breadcrumb={<Link to={path("/dashboards?provider=native")}>Dashboards</Link>}
              actions={
                <>
                  {dash.refresh ? (
                    <span className="chip" title="Auto-refresh interval">
                      <Icon name="clock" size={11} /> every {dash.refresh}
                    </span>
                  ) : null}
                  <button
                    type="button"
                    className="btn"
                    onClick={() => void refresh()}
                    disabled={refreshing}
                    title="Re-run all queries, bypassing the cache"
                  >
                    <Icon name="refresh" className={refreshing ? "spin" : undefined} />
                    Refresh
                  </button>
                </>
              }
            />
            <FilterBar
              dashboardId={dash.id}
              filters={dash.filters}
              values={values}
              onChange={setFilter}
              onReset={() => setParams(new URLSearchParams(), { replace: true })}
            />
            <div className="dash-grid">
              {dash.widgets.map((widget) => (
                <WidgetCard
                  key={widget.id}
                  dashboardId={dash.id}
                  widget={widget}
                  filters={values}
                  refreshMs={refreshMs}
                />
              ))}
            </div>
          </>
        )}
      </QueryState>
    </div>
  );
}
