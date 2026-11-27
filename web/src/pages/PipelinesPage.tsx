import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  isActive,
  useDeletePipeline,
  usePipeline,
  usePipelines,
  useRun,
  useRunPipeline,
  useRuns,
} from "../api/hooks/pipelines";
import { useProjectPath } from "../api/project";
import type { ModelSummary, PipelineSummary, RunStatus, RunSummary } from "../api/types";
import { ConfirmDialog, Dialog } from "../components/Dialog";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, QueryState } from "../components/States";
import { StatusBadge } from "../components/StatusBadge";
import { formatDateTime, formatMs, formatNumber, formatRelative } from "../lib/format";

export function RunButton({ name, compact = false }: { name: string; compact?: boolean }) {
  const runPipeline = useRunPipeline();
  const navigate = useNavigate();
  const path = useProjectPath();
  return (
    <span className="run-button">
      <button
        type="button"
        className={`btn btn-primary${compact ? " btn-sm" : ""}`}
        disabled={runPipeline.isPending}
        onClick={() =>
          runPipeline.mutate(
            { name },
            { onSuccess: (accepted) => navigate(path(`/runs/${encodeURIComponent(accepted.run_id)}`)) },
          )
        }
      >
        <Icon name="play" size={compact ? 11 : 12} /> Run now
      </button>
      {runPipeline.error ? <ErrorState error={runPipeline.error} title="Could not start" compact /> : null}
    </span>
  );
}

/** Run with options: only some models, or a full refresh of incremental loads. */
function RunOptionsDialog({
  open,
  name,
  models,
  onClose,
}: {
  open: boolean;
  name: string;
  models: ModelSummary[];
  onClose: () => void;
}) {
  return (
    <Dialog open={open} onClose={onClose} title={`Run ${name}`}>
      <RunOptions name={name} models={models} onClose={onClose} />
    </Dialog>
  );
}

function RunOptions({ name, models, onClose }: { name: string; models: ModelSummary[]; onClose: () => void }) {
  const runPipeline = useRunPipeline();
  const navigate = useNavigate();
  const path = useProjectPath();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [fullRefresh, setFullRefresh] = useState(false);
  const toggle = (key: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault();
        runPipeline.mutate(
          { name, request: { select: selected.size > 0 ? [...selected] : null, full_refresh: fullRefresh, trigger: "manual" } },
          { onSuccess: (accepted) => navigate(path(`/runs/${encodeURIComponent(accepted.run_id)}`)) },
        );
      }}
    >
      {models.length > 0 ? (
        <fieldset className="check-list">
          <legend className="field-label">Models to build</legend>
          <p className="field-help">Nothing selected = everything the pipeline builds.</p>
          {models.map((m) => {
            const key = `${m.schema}.${m.name}`;
            return (
              <label className="check-row" key={key}>
                <input type="checkbox" checked={selected.has(key)} onChange={() => toggle(key)} />
                <span className="mono">{key}</span>
                <span className="chip chip-sm">{m.materialized}</span>
              </label>
            );
          })}
        </fieldset>
      ) : (
        <p className="muted">This pipeline builds no models.</p>
      )}
      <label className="check-row">
        <input type="checkbox" checked={fullRefresh} onChange={(e) => setFullRefresh(e.target.checked)} />
        Full refresh — rebuild incremental models and reload incremental extracts from scratch
      </label>
      {runPipeline.error ? <ErrorState error={runPipeline.error} title="Could not start" compact /> : null}
      <div className="dialog-actions">
        <button type="button" className="btn" onClick={onClose}>
          Cancel
        </button>
        <button type="submit" className="btn btn-primary" disabled={runPipeline.isPending}>
          <Icon name="play" size={12} /> Run
        </button>
      </div>
    </form>
  );
}

export function RunsTable({ runs, showPipeline = true }: { runs: RunSummary[]; showPipeline?: boolean }) {
  const navigate = useNavigate();
  const path = useProjectPath();
  if (runs.length === 0) return <p className="muted">No runs yet.</p>;
  return (
    <div className="grid-scroll">
      <table className="data-grid clickable">
        <thead>
          <tr>
            <th scope="col">Status</th>
            {showPipeline ? <th scope="col">Pipeline</th> : null}
            <th scope="col">Trigger</th>
            <th scope="col">Started</th>
            <th scope="col" className="num">Duration</th>
            <th scope="col">Error</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => {
            const to = path(`/runs/${encodeURIComponent(r.run_id)}`);
            return (
              <tr key={r.run_id} onClick={() => navigate(to)}>
                <td>
                  <Link to={to} onClick={(e) => e.stopPropagation()}>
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
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function LastRun({ run }: { run: RunSummary | null | undefined }) {
  const path = useProjectPath();
  if (!run) return <span className="muted">never</span>;
  return (
    <Link to={path(`/runs/${encodeURIComponent(run.run_id)}`)}>
      <StatusBadge status={run.status} /> <span className="muted small">{formatRelative(run.started_at)}</span>
    </Link>
  );
}

export function ScheduleCell({ p }: { p: PipelineSummary }) {
  return (
    <>
      {p.schedule ? <code>{p.schedule}</code> : <span className="muted">manual</span>}
      {p.next_run_at ? (
        <div className="muted small" title={formatDateTime(p.next_run_at)}>
          next {formatRelative(p.next_run_at)}
        </div>
      ) : null}
    </>
  );
}

function PipelineRow({ p }: { p: PipelineSummary }) {
  const steps = p.steps;
  const path = useProjectPath();
  return (
    <tr>
      <td>
        <Link to={path(`/pipelines/${encodeURIComponent(p.name)}`)} className="mono strong">
          {p.name}
        </Link>
        {p.description ? <div className="muted small">{p.description}</div> : null}
        {p.error ? (
          <div className="small test-fail wrap" title={p.error}>
            <Icon name="alert" size={11} /> invalid spec: {p.error}
          </div>
        ) : null}
      </td>
      <td>
        <ScheduleCell p={p} />
      </td>
      <td className="small muted">
        {steps.seeds} seeds · {steps.extract} extract · {steps.models} models · {steps.checks} checks
      </td>
      <td>
        <LastRun run={p.last_run} />
      </td>
      <td className="right">
        <RunButton name={p.name} compact />
      </td>
    </tr>
  );
}

/** The active transform engine (a plugin); links to where it is chosen. */
export function TransformBadge({ name }: { name: string | null | undefined }) {
  const path = useProjectPath();
  if (!name) return null;
  return (
    <Link
      className="chip chip-link"
      to={path("/settings")}
      title="Transform engine building the models — change it in Settings"
    >
      <Icon name="plugin" size={11} /> transform: <span className="mono strong">{name}</span>
    </Link>
  );
}

export function PipelinesPage() {
  const pipelines = usePipelines();
  const runs = useRuns({ limit: 10 });
  const path = useProjectPath();
  return (
    <div className="page">
      <PageHeader
        title="Pipelines"
        subtitle={
          <>
            Extract, transform and check in one run — <code>pipelines/*.yml</code>. Pipelines that load data from
            sources are also listed under <Link to={path("/ingestion")}>Ingestion jobs</Link>.
          </>
        }
        actions={<TransformBadge name={pipelines.data?.find((p) => p.transform)?.transform} />}
      />
      <QueryState query={pipelines} feature="Pipelines">
        {(items) => (
          <div className="stack-lg">
            {items.length === 0 ? (
              <EmptyState title="No pipelines yet">
                A pipeline loads data from sources, builds models and runs checks. Start with an ingestion job, or
                write <code>pipelines/&lt;name&gt;.yml</code> in the file editor.
                <div className="empty-actions">
                  <Link className="btn btn-primary" to={path("/ingestion/new")}>
                    <Icon name="plus" /> New ingestion job
                  </Link>
                  <Link className="btn" to={`${path("/files")}?new=pipelines/`}>
                    <Icon name="file" /> New pipeline file
                  </Link>
                </div>
              </EmptyState>
            ) : (
              <div className="panel panel-flush">
                <div className="grid-scroll">
                  <table className="data-grid" aria-label="Pipelines">
                    <thead>
                      <tr>
                        <th scope="col">Pipeline</th>
                        <th scope="col">Schedule</th>
                        <th scope="col">Steps</th>
                        <th scope="col">Last run</th>
                        <th scope="col"><span className="visually-hidden">Actions</span></th>
                      </tr>
                    </thead>
                    <tbody>
                      {items.map((p) => (
                        <PipelineRow key={p.name} p={p} />
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
            <section>
              <h2 className="section-title">
                Recent runs · <Link to={path("/runs")}>all runs</Link>
              </h2>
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

const RUN_FILTERS: (RunStatus | "all")[] = ["all", "running", "success", "failed"];

export function RunsPage() {
  const [status, setStatus] = useState<RunStatus | "all">("all");
  const runs = useRuns({ limit: 200, status: status === "all" ? undefined : status });
  return (
    <div className="page">
      <PageHeader
        title="Runs"
        subtitle="History of pipeline runs with their steps and logs."
        actions={
          <div className="segmented" role="group" aria-label="Filter by status">
            {RUN_FILTERS.map((s) => (
              <button
                key={s}
                type="button"
                className={`btn btn-sm${status === s ? " active" : ""}`}
                aria-pressed={status === s}
                onClick={() => setStatus(s)}
              >
                {s}
              </button>
            ))}
          </div>
        }
      />
      <div className="panel">
        <QueryState query={runs} feature="Runs">
          {(list) => <RunsTable runs={list} />}
        </QueryState>
      </div>
    </div>
  );
}

export function PipelineDetailPage() {
  const { name = "" } = useParams();
  const pipeline = usePipeline(name);
  const runs = useRuns({ pipeline: name, limit: 25 });
  const remove = useDeletePipeline();
  const navigate = useNavigate();
  const path = useProjectPath();
  const [showSpec, setShowSpec] = useState(false);
  const [options, setOptions] = useState(false);
  const [deleting, setDeleting] = useState(false);
  return (
    <div className="page">
      <QueryState query={pipeline} feature="Pipelines">
        {(p) => (
          <div className="stack-lg">
            <PageHeader
              breadcrumb={<Link to={path("/pipelines")}>Pipelines</Link>}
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
                  {p.steps.extract > 0 ? (
                    <Link className="btn" to={path(`/ingestion/${encodeURIComponent(p.name)}/edit`)}>
                      <Icon name="edit" /> Edit ingestion
                    </Link>
                  ) : null}
                  <Link className="btn" to={`${path("/files")}?path=${encodeURIComponent(p.path)}`}>
                    <Icon name="file" /> Edit file
                  </Link>
                  <button type="button" className="btn" onClick={() => setOptions(true)}>
                    Run with options…
                  </button>
                  <RunButton name={p.name} />
                  <button
                    type="button"
                    className="btn btn-ghost btn-icon"
                    aria-label={`Delete pipeline ${p.name}`}
                    title="Delete pipeline"
                    onClick={() => {
                      remove.reset();
                      setDeleting(true);
                    }}
                  >
                    <Icon name="trash" />
                  </button>
                </>
              }
            />
            {p.error ? <ErrorState error={new Error(p.error)} title="The pipeline spec is invalid" /> : null}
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
                          <th scope="col">Model</th>
                          <th scope="col">Materialized</th>
                          <th scope="col">Depends on</th>
                          <th scope="col">Path</th>
                        </tr>
                      </thead>
                      <tbody>
                        {p.models.map((m) => (
                          <tr key={`${m.schema}.${m.name}`}>
                            <td className="mono">
                              <Link
                                to={path(`/models/${encodeURIComponent(m.schema)}/${encodeURIComponent(m.name)}`)}
                              >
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
            <RunOptionsDialog open={options} name={p.name} models={p.models} onClose={() => setOptions(false)} />
            <ConfirmDialog
              open={deleting}
              title="Delete pipeline"
              confirmLabel="Delete"
              danger
              pending={remove.isPending}
              error={remove.error ? <ErrorState error={remove.error} title="Could not delete" compact /> : null}
              onClose={() => setDeleting(false)}
              onConfirm={() => remove.mutate(p.name, { onSuccess: () => navigate(path("/pipelines")) })}
            >
              <p>
                Delete <span className="mono strong">{p.path}</span>? Its schedule stops. Tables it loaded and its
                run history are kept.
              </p>
            </ConfirmDialog>
          </div>
        )}
      </QueryState>
    </div>
  );
}

export function RunDetailPage() {
  const { id = "" } = useParams();
  const run = useRun(id);
  const path = useProjectPath();
  return (
    <div className="page">
      <QueryState query={run} feature="Runs">
        {(r) => (
          <div className="stack-lg">
            <PageHeader
              breadcrumb={
                <>
                  <Link to={path("/runs")}>Runs</Link> /{" "}
                  <Link to={path(`/pipelines/${encodeURIComponent(r.pipeline)}`)}>{r.pipeline}</Link>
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
                  {r.select?.length ? ` · select: ${r.select.join(", ")}` : ""}
                  {r.full_refresh ? " · full refresh" : ""}
                  {isActive(r.status) ? " · refreshing…" : ""}
                </>
              }
              actions={
                r.status === "success" ? (
                  <Link className="btn" to={path("/catalog")}>
                    <Icon name="table" /> Browse the catalog
                  </Link>
                ) : null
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
                          <th scope="col">Status</th>
                          <th scope="col">Kind</th>
                          <th scope="col">Step</th>
                          <th scope="col" className="num">Rows</th>
                          <th scope="col" className="num">Duration</th>
                          <th scope="col">Message</th>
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
