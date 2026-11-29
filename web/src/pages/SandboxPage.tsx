import { useState } from "react";

import { isSandboxMissing, useSandbox, useSandboxLogs, useStartSandbox, useStopSandbox } from "../api/hooks/sandbox";
import type { SandboxService, SandboxState } from "../api/types";
import { ConfirmDialog } from "../components/Dialog";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, Skeleton } from "../components/States";

const STATE_TEXT: Record<SandboxState, string> = {
  stopped: "Stopped",
  starting: "Starting…",
  running: "Running",
  partial: "Partly running",
  error: "Error",
};

function ServiceState({ service }: { service: SandboxService }) {
  if (service.state === "running") {
    return service.healthy ? (
      <span className="badge badge-success">
        <Icon name="check" size={12} /> running
      </span>
    ) : (
      <span className="badge badge-warn">
        <Icon name="alert" size={12} /> unhealthy
      </span>
    );
  }
  if (service.state === "starting") {
    return (
      <span className="badge badge-running">
        <Icon name="refresh" size={12} className="spin" /> starting
      </span>
    );
  }
  return <span className="badge badge-queued">{service.state}</span>;
}

function Logs({ services }: { services: SandboxService[] }) {
  const [service, setService] = useState<string | null>(null);
  const [tail, setTail] = useState(200);
  const logs = useSandboxLogs(service, tail);
  return (
    <section className="stack">
      <h2 className="section-title">Logs</h2>
      <div className="toolbar">
        <select
          className="input input-sm"
          aria-label="Service"
          value={service ?? ""}
          onChange={(e) => setService(e.target.value || null)}
        >
          <option value="">Pick a service…</option>
          {services.map((s) => (
            <option key={s.name} value={s.name}>
              {s.title || s.name}
            </option>
          ))}
        </select>
        <select className="input input-sm" aria-label="Lines" value={tail} onChange={(e) => setTail(Number(e.target.value))}>
          {[100, 200, 1000].map((n) => (
            <option key={n} value={n}>
              last {n} lines
            </option>
          ))}
        </select>
        <button type="button" className="btn btn-sm" disabled={!service || logs.isFetching} onClick={() => void logs.refetch()}>
          <Icon name="refresh" size={12} /> Refresh
        </button>
      </div>
      {service === null ? null : logs.error ? (
        <ErrorState error={logs.error} title="Could not read the logs" compact />
      ) : logs.data ? (
        <pre className="code-block log" aria-label={`Logs of ${service}`}>
          {logs.data.lines.join("\n") || "(no output)"}
        </pre>
      ) : (
        <Skeleton height={120} />
      )}
    </section>
  );
}

/** Hub → Sandbox: local containers that emulate object storage, catalogs, warehouses and sources. */
export function SandboxPage() {
  const sandbox = useSandbox();
  const start = useStartSandbox();
  const stop = useStopSandbox();
  const [stopping, setStopping] = useState(false);
  const [volumes, setVolumes] = useState(false);

  const header = (
    <PageHeader
      title="Sandbox"
      subtitle="Local containers that stand in for real infrastructure — object storage, catalogs, warehouses, source databases — so every store and connector can be tried without an account anywhere."
    />
  );

  if (sandbox.error) {
    return (
      <div className="page">
        {header}
        {isSandboxMissing(sandbox.error) ? (
          <EmptyState title="The sandbox is not available in this build">
            This Platybus server has no sandbox runner. Stores and sources can still be configured by hand.
          </EmptyState>
        ) : (
          <ErrorState error={sandbox.error} title="Could not read the sandbox state" />
        )}
      </div>
    );
  }
  if (!sandbox.data) {
    return (
      <div className="page">
        {header}
        <Skeleton height={160} />
      </div>
    );
  }
  const status = sandbox.data;
  const busy = status.state === "starting" || start.isPending || stop.isPending;
  const anyUp = status.services.some((s) => s.state === "running" || s.state === "starting");

  return (
    <div className="page">
      {header}
      {!status.available ? (
        <div className="notice notice-warn" role="status">
          <div className="notice-title">
            <Icon name="alert" /> The sandbox cannot run on this machine
          </div>
          <p className="notice-text">{status.reason ?? "Docker is required."}</p>
        </div>
      ) : null}
      <div className="panel stack">
        <div className="toolbar">
          <span className="strong">State:</span>
          <span className={status.state === "error" ? "test-fail" : status.state === "running" ? "test-ok" : ""} role="status">
            {status.state === "starting" ? <span className="spinner spinner-xs" /> : null} {STATE_TEXT[status.state]}
          </span>
          <span className="toolbar-spacer" />
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={!status.available || busy || status.state === "running"}
            onClick={() => start.mutate(undefined)}
            title="Starts every service except the on-demand ones (BI tools); start those one by one below."
          >
            <Icon name="play" size={11} /> Start all
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={!status.available || stop.isPending || !anyUp}
            onClick={() => {
              stop.reset();
              setStopping(true);
            }}
          >
            <Icon name="stop" size={11} /> Stop
          </button>
        </div>
        {status.state === "starting" ? (
          <p className="muted small">
            The first start downloads the container images and can take a few minutes; this page refreshes by itself.
          </p>
        ) : null}
        {status.error ? <pre className="notice-message test-fail">{status.error}</pre> : null}
        {start.error ? <ErrorState error={start.error} title="Could not start" compact /> : null}
      </div>

      <div className="panel panel-flush">
        <div className="grid-scroll">
          <table className="data-grid" aria-label="Sandbox services">
            <thead>
              <tr>
                <th scope="col">Service</th>
                <th scope="col">Kind</th>
                <th scope="col">State</th>
                <th scope="col">Endpoints</th>
                <th scope="col">Image</th>
                <th scope="col"><span className="visually-hidden">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {status.services.length === 0 ? (
                <tr>
                  <td colSpan={6} className="muted">
                    No sandbox services are defined by the installed plugins.
                  </td>
                </tr>
              ) : null}
              {status.services.map((s) => (
                <tr key={s.name}>
                  <td>
                    <span className="strong">{s.title || s.name}</span> <span className="mono muted small">{s.name}</span>
                    {s.description ? <div className="muted small">{s.description}</div> : null}
                    {s.depends_on.length ? <div className="muted small">needs {s.depends_on.join(", ")}</div> : null}
                  </td>
                  <td>
                    <span className="chip chip-sm">{s.kind}</span>
                    {s.on_demand ? (
                      <span className="chip chip-sm" title="Not started by Start all: start it when you need it">
                        on demand
                      </span>
                    ) : null}
                    {s.plugin ? <div className="muted small">{s.plugin} plugin</div> : null}
                  </td>
                  <td>
                    <ServiceState service={s} />
                  </td>
                  <td className="small">
                    {Object.entries(s.endpoints).length ? (
                      <dl className="kv kv-compact">
                        {Object.entries(s.endpoints).map(([k, v]) => (
                          <div key={k}>
                            <dt>{k}</dt>
                            <dd className="mono url-wrap">{v}</dd>
                          </div>
                        ))}
                      </dl>
                    ) : s.ports.length ? (
                      <span className="mono">{s.ports.map((p) => `127.0.0.1:${p}`).join(", ")}</span>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                  <td className="mono small muted">{s.image}</td>
                  <td className="right">
                    {s.state !== "running" && s.state !== "starting" ? (
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={!status.available || busy}
                        onClick={() => start.mutate([s.name])}
                      >
                        <Icon name="play" size={11} /> Start
                      </button>
                    ) : s.on_demand && s.state === "running" ? (
                      <button
                        type="button"
                        className="btn btn-sm"
                        aria-label={`Stop ${s.title || s.name}`}
                        disabled={!status.available || busy}
                        onClick={() => stop.mutate({ services: [s.name] })}
                      >
                        <Icon name="close" size={11} /> Stop
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="notice notice-warn" role="note">
        <div className="notice-title">
          <Icon name="key" /> For development only
        </div>
        <p className="notice-text">
          Sandbox services use fixed, publicly known credentials and listen on the loopback interface (127.0.0.1) only.
          Never put real data in them and never expose their ports.
        </p>
      </div>

      <Logs services={status.services} />

      <ConfirmDialog
        open={stopping}
        title="Stop the sandbox"
        confirmLabel={volumes ? "Stop and delete data" : "Stop"}
        danger={volumes}
        pending={stop.isPending}
        error={stop.error ? <ErrorState error={stop.error} title="Could not stop" compact /> : null}
        onClose={() => setStopping(false)}
        onConfirm={() => stop.mutate({ volumes }, { onSuccess: () => setStopping(false) })}
      >
        <p>Stop every sandbox container? Projects that use them lose their stores and sources until it is started again.</p>
        <label className="check-row">
          <input type="checkbox" checked={volumes} onChange={(e) => setVolumes(e.target.checked)} />
          Also delete the sandbox data (volumes) — cannot be undone
        </label>
      </ConfirmDialog>
    </div>
  );
}
