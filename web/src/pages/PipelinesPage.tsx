import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { isActive, usePipeline, usePipelines, useRun, useRunPipeline, useRuns } from "../api/hooks/pipelines";
import type { PipelineSummary, RunSummary } from "../api/types";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { ErrorState, QueryState } from "../components/States";
import { StatusBadge } from "../components/StatusBadge";
import { formatDateTime, formatMs, formatNumber, formatRelative } from "../lib/format";

function RunButton({ name, compact = false }: { name: string; compact?: boolean }) {
  const runPipeline = useRunPipeline();
  const navigate = useNavigate();
  return (
    <span className="run-button">
      <button
        type="button"
        className={`btn btn-primary${compact ? " btn-sm" : ""}`}
        disabled={runPipeline.isPending}
        onClick={() =>
          runPipeline.mutate(
            { name },
            { onSuccess: (accepted) => navigate(`/runs/${encodeURIComponent(accepted.run_id)}`) },
          )
        }
      >
        <Icon name="play" size={compact ? 11 : 12} /> Run now
      </button>
      {runPipeline.error ? <ErrorState error={runPipeline.error} title="Could not start" compact /> : null}
    </span>
  );
}

export function RunsTable({ runs, showPipeline = true }: { runs: RunSummary[]; showPipeline?: boolean }) {
  const navigate = useNavigate();
  if (runs.length === 0) return <p className="muted">No runs yet.</p>;
  return (
    <div className="grid-scroll">
      <table className="data-grid clickable">
        <thead>
          <tr>
            <th>Status</th>
            {showPipeline ? <th>Pipeline</th> : null}
            <th>Trigger</th>
            <th>Started</th>
            <th className="num">Duration</th>
            <th>Error</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.run_id} onClick={() => navigate(`/runs/${encodeURIComponent(r.run_id)}`)}>
              <td>
                <Link to={`/runs/${encodeURIComponent(r.run_id)}`} onClick={(e) => e.stopPropagation()}>
                  <StatusBadge status={r.status} />
                </Link>
              </td>
              {showPipeline ? <td className="mono">{r.pipeline}</td> : null}
              <td className="muted">{r.trigger}</td>
              <td title={formatDateTime(r.started_at)}>{formatRelative(r.started_at)}</td>
              <td className="num">{isActive(r.status) ? "…" : formatMs(r.duration_ms)}</td>
              <td className="error-cell" title={r.error ?? undefined}>
                {r.error ?? ""}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function PipelineRow({ p }: { p: PipelineSummary }) {
  const steps = p.steps;
  return (
    <tr>
      <td>
        <Link to={`/pipelines/${encodeURIComponent(p.name)}`} className="mono strong">
          {p.name}
        </Link>
        {p.description ? <div className="muted small">{p.description}</div> : null}
      </td>
      <td>
        {p.schedule ? <code>{p.schedule}</code> : <span className="muted">manual</span>}
        {p.next_run_at ? (
          <div className="muted small" title={formatDateTime(p.next_run_at)}>
            next {formatRelative(p.next_run_at)}
          </div>
        ) : null}
      </td>
      <td className="small muted">
        {steps.seeds} seeds · {steps.extract} extract · {steps.models} models · {steps.checks} checks
      </td>
      <td>
        {p.last_run ? (
          <Link to={`/runs/${encodeURIComponent(p.last_run.run_id)}`}>
            <StatusBadge status={p.last_run.status} />{" "}
            <span className="muted small">{formatRelative(p.last_run.started_at)}</span>
          </Link>
        ) : (
          <span className="muted">never</span>
        )}
      </td>
      <td className="right">
        <RunButton name={p.name} compact />
      </td>
    </tr>
  );
}

/** The active transform engine (a plugin); links to where it is chosen. */
function TransformBadge({ name }: { name: string | null | undefined }) {
  if (!name) return null;
  return (
    <Link className="chip chip-link" to="/plugins" title="Transform engine building the models — change it in Plugins">
      <Icon name="plugin" size={11} /> transform: <span className="mono strong">{name}</span>
    </Link>
  );
}

export function PipelinesPage() {
  const pipelines = usePipelines();
  const runs = useRuns({ limit: 50 });
  return (
    <div className="page">
      <PageHeader
        title="Pipelines"
        subtitle="Extract, transform and check — defined in pipelines/*.yml"
        actions={<TransformBadge name={pipelines.data?.find((p) => p.transform)?.transform} />}
      />
      <QueryState query={pipelines} feature="Pipelines">
        {(items) => (
          <div className="stack-lg">
            <div className="panel">
              {items.length === 0 ? (
                <p className="muted">No pipelines in this project.</p>
              ) : (
                <div className="grid-scroll">
                  <table className="data-grid">
                    <thead>
                      <tr>
                        <th>Pipeline</th>
                        <th>Schedule</th>
                        <th>Steps</th>
                        <th>Last run</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {items.map((p) => (
                        <PipelineRow key={p.name} p={p} />
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
            <section>
              <h2 className="section-title">Recent runs</h2>
              <div className="panel">
                <QueryState query={runs} feature="Runs">
                  {(list) => <RunsTable runs={list} />}
                </QueryState>
              </div>
            </section>
          </div>
        )}
      </QueryState>
    </div>
  );
}

export function PipelineDetailPage() {
  const { name = "" } = useParams();
  const pipeline = usePipeline(name);
  const runs = useRuns({ pipeline: name, limit: 25 });
  const [showSpec, setShowSpec] = useState(false);
  return (
    <div className="page">
      <QueryState query={pipeline} feature="Pipelines">
        {(p) => (
          <div className="stack-lg">
            <PageHeader
              breadcrumb={<Link to="/pipelines">Pipelines</Link>}
              title={<span className="mono">{p.name}</span>}
              subtitle={
                <>
                  {p.description ?? ""}
                  {p.schedule ? (
                    <>
                      {" "}
                      <code>{p.schedule}</code>
                      {p.next_run_at ? ` · next ${formatRelative(p.next_run_at)}` : ""}
                    </>
                  ) : null}
                </>
              }
              actions={
                <>
                  <TransformBadge name={p.transform} />
                  <RunButton name={p.name} />
                </>
              }
            />
            <section>
              <h2 className="section-title">Runs</h2>
              <div className="panel">
                <QueryState query={runs}>{(list) => <RunsTable runs={list} showPipeline={false} />}</QueryState>
              </div>
            </section>
            <section>
              <h2 className="section-title">Models</h2>
              <div className="panel">
                {p.models.length === 0 ? (
                  <p className="muted">This pipeline builds no models.</p>
                ) : (
                  <div className="grid-scroll">
                    <table className="data-grid">
                      <thead>
                        <tr>
                          <th>Model</th>
                          <th>Materialized</th>
                          <th>Depends on</th>
                          <th>Path</th>
                        </tr>
                      </thead>
                      <tbody>
                        {p.models.map((m) => (
                          <tr key={`${m.schema}.${m.name}`}>
                            <td className="mono">
                              <Link to={`/catalog/${encodeURIComponent(m.schema)}/${encodeURIComponent(m.name)}`}>
                                {m.schema}.{m.name}
                              </Link>
                            </td>
                            <td>
                              <span className="chip chip-sm">{m.materialized}</span>
                            </td>
                            <td className="small mono muted">{m.depends_on.join(", ") || "—"}</td>
                            <td className="small mono muted">{m.path}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </section>
            <section>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setShowSpec((v) => !v)}>
                <Icon name={showSpec ? "chevronDown" : "chevronRight"} size={14} /> Spec
              </button>
              {showSpec ? <pre className="code-block">{JSON.stringify(p.spec, null, 2)}</pre> : null}
            </section>
          </div>
        )}
      </QueryState>
    </div>
  );
}

export function RunDetailPage() {
  const { id = "" } = useParams();
  const run = useRun(id);
  return (
    <div className="page">
      <QueryState query={run} feature="Runs">
        {(r) => (
          <div className="stack-lg">
            <PageHeader
              breadcrumb={
                <>
                  <Link to="/pipelines">Pipelines</Link> /{" "}
                  <Link to={`/pipelines/${encodeURIComponent(r.pipeline)}`}>{r.pipeline}</Link>
                </>
              }
              title={
                <span className="run-title">
                  Run <span className="mono">{r.run_id.slice(0, 12)}</span> <StatusBadge status={r.status} />
                </span>
              }
              subtitle={
                <>
                  {r.trigger} · started {formatDateTime(r.started_at)}
                  {r.duration_ms !== null ? ` · ${formatMs(r.duration_ms)}` : ""}
                  {isActive(r.status) ? " · refreshing…" : ""}
                </>
              }
            />
            {r.error ? <ErrorState error={new Error(r.error)} title="Run failed" /> : null}
            <section>
              <h2 className="section-title">Steps</h2>
              <div className="panel">
                {r.steps.length === 0 ? (
                  <p className="muted">No steps recorded yet.</p>
                ) : (
                  <div className="grid-scroll">
                    <table className="data-grid">
                      <thead>
                        <tr>
                          <th>Status</th>
                          <th>Kind</th>
                          <th>Step</th>
                          <th className="num">Rows</th>
                          <th className="num">Duration</th>
                          <th>Message</th>
                        </tr>
                      </thead>
                      <tbody>
                        {r.steps.map((s, i) => (
                          <tr key={`${s.name}-${i}`}>
                            <td>
                              <StatusBadge status={s.status} />
                            </td>
                            <td className="muted">{s.kind}</td>
                            <td className="mono">{s.name}</td>
                            <td className="num">{s.rows == null ? "—" : formatNumber(s.rows)}</td>
                            <td className="num">{formatMs(s.duration_ms)}</td>
                            <td className="small">{s.message ?? ""}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </section>
            <section>
              <h2 className="section-title">Log</h2>
              <pre className="code-block log">{r.log || "(empty)"}</pre>
            </section>
          </div>
        )}
      </QueryState>
    </div>
  );
}
