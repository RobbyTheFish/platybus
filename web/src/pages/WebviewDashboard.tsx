import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import { useDashboardProviders, useProviderDashboards } from "../api/hooks/plugins";
import { useProjectPath } from "../api/project";
import { Icon } from "../components/Icon";
import { EmptyState, ErrorState, Skeleton } from "../components/States";
import { safeHttpUrl } from "../lib/url";

/** How long a frame may stay silent before we suspect it is blocked. */
export const FRAME_TIMEOUT_MS = 8000;

/** What external BI tools need to work inside a frame — and nothing more. */
const SANDBOX = "allow-scripts allow-same-origin allow-forms allow-popups allow-downloads";

type FrameState = "loading" | "loaded" | "timeout";

function Frame({ url, title, nonce }: { url: string; title: string; nonce: number }) {
  const [state, setState] = useState<FrameState>("loading");

  useEffect(() => {
    setState("loading");
    const timer = window.setTimeout(() => setState((s) => (s === "loading" ? "timeout" : s)), FRAME_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [url, nonce]);

  // An https Platybus cannot embed an http tool at all (mixed content).
  const mixed = window.location.protocol === "https:" && url.startsWith("http:");

  return (
    <>
      <div
        className={`webview-hint${state === "timeout" || mixed ? " webview-hint-warn" : ""}`}
        role={state === "timeout" || mixed ? "alert" : "note"}
      >
        <Icon name={state === "timeout" || mixed ? "alert" : "external"} size={12} />
        <span>
          {mixed
            ? "This page is served over https, so the browser refuses to embed an http address. "
            : state === "timeout"
              ? "The page has not loaded yet — it may forbid being embedded (X-Frame-Options / CSP frame-ancestors) or be unreachable from your browser. "
              : state === "loading"
                ? "Loading… "
                : "Blank or “refused to connect”? The tool forbids embedding or needs a sign-in. "}
          <a href={url} target="_blank" rel="noopener noreferrer">
            Open in a new tab
          </a>
        </span>
      </div>
      <iframe
        key={nonce}
        className="webview-frame"
        src={url}
        title={title}
        sandbox={SANDBOX}
        allow="fullscreen; clipboard-write"
        referrerPolicy="no-referrer"
        loading="eager"
        onLoad={() => setState("loaded")}
      />
    </>
  );
}

/** One dashboard of a web-view provider, embedded in an iframe that fills the page. */
export function WebviewDashboard() {
  const path = useProjectPath();
  const { provider: providerName = "", id = "" } = useParams();
  const providers = useDashboardProviders();
  const provider = providers.data?.find((p) => p.name === providerName);
  const entries = useProviderDashboards(providerName, Boolean(provider) && !provider?.error);
  const [nonce, setNonce] = useState(0);

  const back = path(`/dashboards?provider=${encodeURIComponent(providerName)}`);
  const entry = entries.data?.find((e) => e.id === id);
  const url = safeHttpUrl(entry?.url);
  const title = entry?.title ?? id;

  let body;
  if (providers.error) body = <ErrorState error={providers.error} />;
  else if (providers.data === undefined) body = <Skeleton height={240} />;
  else if (!provider) {
    body = (
      <EmptyState title={`The provider “${providerName}” is not enabled`}>
        Enable it on the <Link to={path("/settings/plugins")}>Plugins</Link> page.
      </EmptyState>
    );
  } else if (provider.error) {
    body = (
      <EmptyState title={`${provider.title} is not configured`}>
        <pre className="card-error-text">{provider.error}</pre>
        <div className="empty-actions">
          <Link className="btn btn-primary" to={path(`/settings/plugins?configure=${encodeURIComponent(provider.name)}`)}>
            <Icon name="settings" /> Configure {provider.title}
          </Link>
        </div>
      </EmptyState>
    );
  } else if (entries.error) body = <ErrorState error={entries.error} />;
  else if (entries.data === undefined) body = <Skeleton height={240} />;
  else if (!entry) {
    body = (
      <EmptyState title="Dashboard not found">
        {provider.title} has no dashboard “{id}”. <Link to={back}>Back to the list</Link>
      </EmptyState>
    );
  } else if (entry.error || !url) {
    body = (
      <ErrorState
        error={new Error(entry.error ?? "This dashboard has no valid http(s) URL.")}
        title="This dashboard cannot be shown"
      />
    );
  } else body = <Frame url={url} title={title} nonce={nonce} />;

  return (
    <div className="webview">
      <div className="webview-bar">
        <Link className="btn btn-ghost btn-sm" to={back}>
          <Icon name="chevronLeft" /> {provider?.title ?? "Dashboards"}
        </Link>
        <h1 className="webview-title">{title}</h1>
        {url ? (
          <>
            <button type="button" className="btn btn-sm" onClick={() => setNonce((n) => n + 1)}>
              <Icon name="refresh" size={12} /> Reload
            </button>
            <a className="btn btn-sm" href={url} target="_blank" rel="noopener noreferrer">
              <Icon name="external" size={12} /> Open in new tab
            </a>
          </>
        ) : null}
      </div>
      <div className="webview-body">{body}</div>
    </div>
  );
}
