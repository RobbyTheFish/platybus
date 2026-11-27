import { Link, useSearchParams } from "react-router";

import { isApiError } from "../api/client";
import { useProjectPath } from "../api/project";
import { useDashboards } from "../api/hooks/dashboards";
import { useDashboardProviders, useProviderDashboards } from "../api/hooks/plugins";
import type { DashboardProvider } from "../api/types";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, QueryState, Skeleton } from "../components/States";
import { safeHttpUrl } from "../lib/url";

const cardSkeleton = (
  <div className="card-grid">
    {[0, 1, 2].map((i) => (
      <div className="card" key={i}>
        <Skeleton height={16} width="50%" />
        <Skeleton height={11} />
      </div>
    ))}
  </div>
);

/** Dashboards as code, served by the `native` dashboards plugin. */
function NativeDashboards() {
  const path = useProjectPath();
  const dashboards = useDashboards();
  if (isApiError(dashboards.error) && dashboards.error.isMissingEndpoint) {
    return (
      <EmptyState title="Native dashboards are not installed">
        The built-in dashboards come from the <code>native</code> plugin, which this server does not have.
        Install it (<code>pip install &apos;platybus[standard]&apos;</code>) or pick another provider on the{" "}
        <Link to={path("/settings/plugins")}>Plugins</Link> page.
      </EmptyState>
    );
  }
  return (
    <QueryState query={dashboards} skeleton={cardSkeleton}>
      {(items) =>
        items.length === 0 ? (
          <EmptyState title="No dashboards yet">
            Add a YAML file to <code>dashboards/</code> in your project — see <code>docs/dashboards.md</code>.
          </EmptyState>
        ) : (
          <div className="card-grid">
            {items.map((d) => (
              <Link
                key={d.id}
                to={path(`/dashboards/${encodeURIComponent(d.id)}`)}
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
  );
}

/** Shown for a provider that is enabled but cannot start (usually: no settings yet). */
function NotConfigured({ provider }: { provider: DashboardProvider }) {
  const path = useProjectPath();
  return (
    <EmptyState title={`${provider.title} is not configured`}>
      <p>
        Tell Platybus where your {provider.title} lives to show its dashboards here, next to the native ones.
      </p>
      {provider.error ? <pre className="card-error-text">{provider.error}</pre> : null}
      <div className="empty-actions">
        <Link className="btn btn-primary" to={path(`/settings/plugins?configure=${encodeURIComponent(provider.name)}`)}>
          <Icon name="settings" /> Configure {provider.title}
        </Link>
      </div>
    </EmptyState>
  );
}

/** Dashboards of an external tool (Superset, Redash, …) shown as web views. */
function WebviewDashboards({ provider }: { provider: DashboardProvider }) {
  const path = useProjectPath();
  const entries = useProviderDashboards(provider.name);
  const home = safeHttpUrl(provider.home_url);
  return (
    <QueryState query={entries} skeleton={cardSkeleton}>
      {(items) =>
        items.length === 0 ? (
          <EmptyState title={`No dashboards from ${provider.title}`}>
            {provider.title} returned no dashboards. List them by hand in the provider&apos;s settings (
            <Link to={path(`/settings/plugins?configure=${encodeURIComponent(provider.name)}`)}>Plugins</Link>) when its API is
            not reachable from the Platybus server.
          </EmptyState>
        ) : (
          <div className="stack">
            <div className="card-grid">
              {items.map((d) =>
                d.error || !safeHttpUrl(d.url) ? (
                  <div key={d.id} className="card card-error">
                    <div className="card-title">
                      <Icon name="alert" />
                      <span>{d.title}</span>
                    </div>
                    <pre className="card-error-text">{d.error ?? "This dashboard has no valid http(s) URL."}</pre>
                  </div>
                ) : (
                  <Link
                    key={d.id}
                    to={path(`/dashboards/p/${encodeURIComponent(provider.name)}/${encodeURIComponent(d.id)}`)}
                    className="card card-link"
                  >
                    <div className="card-title">
                      <Icon name="external" />
                      <span>{d.title}</span>
                    </div>
                    {d.description ? <p className="card-desc">{d.description}</p> : null}
                    <p className="muted small url-wrap">{d.url}</p>
                  </Link>
                ),
              )}
            </div>
            {home ? (
              <p className="muted small">
                Web views of{" "}
                <a href={home} target="_blank" rel="noopener noreferrer">
                  {home} <Icon name="external" size={11} />
                </a>
              </p>
            ) : null}
          </div>
        )
      }
    </QueryState>
  );
}

function ProviderTabs({
  providers,
  active,
  onSelect,
}: {
  providers: DashboardProvider[];
  active: string;
  onSelect: (name: string) => void;
}) {
  return (
    <div className="tabs page-tabs" role="tablist" aria-label="Dashboard provider">
      {providers.map((p) => (
        <button
          key={p.name}
          type="button"
          role="tab"
          aria-selected={p.name === active}
          className={`tab${p.name === active ? " active" : ""}`}
          onClick={() => onSelect(p.name)}
        >
          {p.title}
          {p.mode === "webview" ? <span className="chip chip-sm">web view</span> : null}
          {p.error ? <Icon name="alert" size={12} title="Not configured" className="tab-warn" /> : null}
        </button>
      ))}
    </div>
  );
}

export function DashboardsPage() {
  const path = useProjectPath();
  const providers = useDashboardProviders();
  const [params, setParams] = useSearchParams();

  // An older server has no provider API: behave like the single built-in provider.
  const legacy = isApiError(providers.error) && providers.error.isMissingEndpoint;
  const list = providers.data ?? [];
  const requested = params.get("provider");
  const active = list.find((p) => p.name === requested) ?? list[0];

  let body;
  if (legacy) body = <NativeDashboards />;
  else if (providers.error) body = <ErrorState error={providers.error} />;
  else if (providers.data === undefined) body = cardSkeleton;
  else if (!active) {
    body = (
      <EmptyState title="No dashboard provider is enabled">
        Dashboards come from plugins — the native YAML dashboards, or web views of Superset and Redash.
        <div className="empty-actions">
          <Link className="btn btn-primary" to={path("/settings/plugins")}>
            <Icon name="plugin" /> Open plugins
          </Link>
        </div>
      </EmptyState>
    );
  } else if (active.error) body = <NotConfigured provider={active} />;
  else if (active.mode === "native") body = <NativeDashboards />;
  else body = <WebviewDashboards provider={active} />;

  return (
    <div className="page">
      <PageHeader
        title="Dashboards"
        subtitle={
          !active || active.mode === "native"
            ? "Dashboards as code from dashboards/*.yml"
            : `Dashboards of ${active.title}, shown as web views`
        }
      />
      {list.length > 1 && active ? (
        <ProviderTabs
          providers={list}
          active={active.name}
          onSelect={(name) => setParams({ provider: name }, { replace: true })}
        />
      ) : null}
      {requested && list.length > 0 && active?.name !== requested ? (
        <p className="muted small">
          The provider “{requested}” is not enabled — showing {active?.title}.
        </p>
      ) : null}
      {body}
    </div>
  );
}
