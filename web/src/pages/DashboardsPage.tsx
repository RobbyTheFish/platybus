import { Link } from "react-router";

import { useDashboards } from "../api/hooks/dashboards";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, QueryState, Skeleton } from "../components/States";

export function DashboardsPage() {
  const dashboards = useDashboards();
  return (
    <div className="page">
      <PageHeader title="Dashboards" subtitle="Dashboards as code from dashboards/*.yml" />
      <QueryState
        query={dashboards}
        skeleton={
          <div className="card-grid">
            {[0, 1, 2].map((i) => (
              <div className="card" key={i}>
                <Skeleton height={18} width="50%" />
                <Skeleton height={12} />
              </div>
            ))}
          </div>
        }
      >
        {(items) =>
          items.length === 0 ? (
            <EmptyState title="No dashboards yet">
              Add a YAML file to <code>dashboards/</code> in your project — see{" "}
              <code>docs/dashboards.md</code>.
            </EmptyState>
          ) : (
            <div className="card-grid">
              {items.map((d) => (
                <Link
                  key={d.id}
                  to={`/dashboards/${encodeURIComponent(d.id)}`}
                  className={`card card-link${d.error ? " card-error" : ""}`}
                >
                  <div className="card-title">
                    <Icon name="dashboard" />
                    <span>{d.title}</span>
                  </div>
                  {d.error ? (
                    <pre className="card-error-text">{d.error}</pre>
                  ) : (
                    <>
                      {d.description ? <p className="card-desc">{d.description}</p> : null}
                      <p className="muted small">
                        {d.widget_count} widget{d.widget_count === 1 ? "" : "s"} · {d.id}.yml
                      </p>
                    </>
                  )}
                </Link>
              ))}
            </div>
          )
        }
      </QueryState>
    </div>
  );
}
