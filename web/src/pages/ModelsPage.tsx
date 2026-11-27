import { lazy, Suspense, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { useFileContent, useSaveFile } from "../api/hooks/files";
import { useProject, useServices } from "../api/hooks/hub";
import { useModel, useModels, usePipelines, useRunPipeline } from "../api/hooks/pipelines";
import { usePlugins, usePluginSelection, useSetPluginSelection } from "../api/hooks/plugins";
import { useProjectId, useProjectPath } from "../api/project";
import type { ModelSummary } from "../api/types";
import { ConfirmDialog, Dialog } from "../components/Dialog";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, QueryState, Skeleton } from "../components/States";
import { errorMessage } from "../lib/errors";

const CodeEditor = lazy(() => import("../editor/CodeEditor"));

function modelKey(m: Pick<ModelSummary, "schema" | "name">): string {
  return `${m.schema}.${m.name}`;
}

/** The project's transform engine, switchable among the installed ones its primary store supports. */
export function EngineSwitch() {
  const id = useProjectId();
  const plugins = usePlugins();
  const selection = usePluginSelection();
  const project = useProject(id);
  const services = useServices();
  const set = useSetPluginSelection();
  const [pending, setPending] = useState<string | null>(null);

  const engines = (plugins.data ?? []).filter((p) => p.kind === "transform" && !p.error);
  const current = selection.data?.transform ?? engines.find((p) => p.active)?.name ?? project.data?.transform ?? null;
  const primary = project.data?.stores.find((s) => s.primary);
  const storeType = services.data?.stores.find((t) => t.key === primary?.type);
  const supported = (name: string) => !storeType?.transforms || storeType.transforms.includes(name);

  if (plugins.isLoading) return <Skeleton height={22} width={160} />;
  if (engines.length === 0) return <span className="muted small">No transform engine installed</span>;
  return (
    <>
      <label className="inline-field">
        <span className="muted small">Engine</span>
        <select
          className="input input-sm"
          aria-label="Transform engine"
          value={current ?? ""}
          disabled={set.isPending}
          onChange={(e) => {
            set.reset();
            setPending(e.target.value);
          }}
        >
          {current === null ? <option value="">(none)</option> : null}
          {engines.map((p) => (
            <option key={p.name} value={p.name} disabled={!supported(p.name)}>
              {p.title || p.name}
              {supported(p.name) ? "" : ` — not supported by ${storeType?.title ?? "the store"}`}
            </option>
          ))}
        </select>
      </label>
      <ConfirmDialog
        open={pending !== null}
        title="Switch the transform engine"
        confirmLabel="Switch"
        pending={set.isPending}
        error={set.error ? <ErrorState error={set.error} title="Could not switch" compact /> : null}
        onClose={() => setPending(null)}
        onConfirm={() =>
          pending && set.mutate({ transform: pending, dashboards: selection.data?.dashboards ?? null }, { onSuccess: () => setPending(null) })
        }
      >
        <p>
          Build the models with <span className="mono strong">{pending}</span> instead of{" "}
          <span className="mono">{current ?? "nothing"}</span>? The choice is saved to <code>plugins.yml</code>; models
          are rebuilt on the next run.
        </p>
      </ConfirmDialog>
    </>
  );
}

function RunSelectedDialog({
  open,
  selected,
  onClose,
}: {
  open: boolean;
  selected: string[];
  onClose: () => void;
}) {
  const pipelines = usePipelines();
  const run = useRunPipeline();
  const navigate = useNavigate();
  const path = useProjectPath();
  const candidates = (pipelines.data ?? []).filter((p) => p.steps.models > 0);
  const [pipeline, setPipeline] = useState("");
  const chosen = pipeline || candidates[0]?.name || "";
  const [fullRefresh, setFullRefresh] = useState(false);
  return (
    <Dialog open={open} onClose={onClose} title="Run models">
      <div className="stack">
        <p className="small">
          {selected.length ? (
            <>
              Build <span className="mono">{selected.join(", ")}</span>
            </>
          ) : (
            "Build every model"
          )}{" "}
          with a pipeline&apos;s variables and checks.
        </p>
        {candidates.length === 0 ? (
          <p className="test-fail small">
            No pipeline builds models yet: add <code>transform: {"{}"}</code> to a pipeline in Files.
          </p>
        ) : (
          <label className="field">
            <span className="field-label">Pipeline</span>
            <select className="input" value={chosen} onChange={(e) => setPipeline(e.target.value)}>
              {candidates.map((p) => (
                <option key={p.name} value={p.name}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="check-row">
          <input type="checkbox" checked={fullRefresh} onChange={(e) => setFullRefresh(e.target.checked)} />
          Full refresh (rebuild incremental models from scratch)
        </label>
        {run.error ? <ErrorState error={run.error} title="Could not start" compact /> : null}
        <div className="dialog-actions">
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!chosen || run.isPending}
            onClick={() =>
              run.mutate(
                {
                  name: chosen,
                  request: { select: selected.length ? selected : null, full_refresh: fullRefresh, trigger: "manual" },
                },
                { onSuccess: (accepted) => navigate(path(`/runs/${encodeURIComponent(accepted.run_id)}`)) },
              )
            }
          >
            <Icon name="play" size={12} /> Run
          </button>
        </div>
      </div>
    </Dialog>
  );
}

/** Transform → Models: the models of the project, the engine that builds them, runs. */
export function ModelsPage() {
  const models = useModels();
  const path = useProjectPath();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [running, setRunning] = useState(false);
  const toggle = (key: string) =>
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  return (
    <div className="page">
      <PageHeader
        title="Models"
        subtitle={
          <>
            SQL models in <code>models/</code>, built by the transform engine in dependency order. Runs:{" "}
            <Link to={path("/runs")}>history</Link>.
          </>
        }
        actions={
          <>
            <EngineSwitch />
            <Link className="btn" to={`${path("/files")}?new=models/`}>
              <Icon name="plus" /> New model
            </Link>
            <button type="button" className="btn btn-primary" onClick={() => setRunning(true)}>
              <Icon name="play" size={12} /> {selected.size ? `Run ${selected.size} selected` : "Run models"}
            </button>
          </>
        }
      />
      <QueryState query={models} feature="Models">
        {(list) =>
          list.length === 0 ? (
            <EmptyState title="No models yet">
              A model is a <code>select</code> in <code>models/&lt;schema&gt;/&lt;name&gt;.sql</code>; it becomes a table or
              view in the store. Reference other models with <code>{"{{ ref('name') }}"}</code>.
              <div className="empty-actions">
                <Link className="btn btn-primary" to={`${path("/files")}?new=models/`}>
                  <Icon name="plus" /> New model
                </Link>
              </div>
            </EmptyState>
          ) : (
            <div className="panel panel-flush">
              <div className="grid-scroll">
                <table className="data-grid" aria-label="Models">
                  <thead>
                    <tr>
                      <th scope="col" className="w-check">
                        <input
                          type="checkbox"
                          aria-label="Select all models"
                          checked={selected.size === list.length}
                          onChange={(e) => setSelected(e.target.checked ? new Set(list.map(modelKey)) : new Set())}
                        />
                      </th>
                      <th scope="col">Model</th>
                      <th scope="col">Materialized</th>
                      <th scope="col">Depends on</th>
                      <th scope="col">Tags</th>
                      <th scope="col">File</th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.map((m) => {
                      const key = modelKey(m);
                      return (
                        <tr key={key}>
                          <td>
                            <input
                              type="checkbox"
                              aria-label={`Select ${key}`}
                              checked={selected.has(key)}
                              onChange={() => toggle(key)}
                            />
                          </td>
                          <td className="mono">
                            <Link to={path(`/models/${encodeURIComponent(m.schema)}/${encodeURIComponent(m.name)}`)}>{key}</Link>
                          </td>
                          <td>
                            <span className="chip chip-sm">{m.materialized}</span>
                          </td>
                          <td className="small mono muted">{[...m.depends_on, ...(m.sources ?? [])].join(", ") || "—"}</td>
                          <td className="small">{m.tags.join(", ")}</td>
                          <td className="small mono muted">{m.path}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )
        }
      </QueryState>
      <RunSelectedDialog open={running} selected={[...selected]} onClose={() => setRunning(false)} />
    </div>
  );
}

/** One model: its SQL (editable through the files API) and the compiled SQL. */
export function ModelDetailPage() {
  const { schema = "", name = "" } = useParams();
  const model = useModel(schema, name);
  const path = useProjectPath();
  const [tab, setTab] = useState<"sql" | "compiled">("sql");
  const [running, setRunning] = useState(false);
  return (
    <div className="page">
      <QueryState query={model} feature="Models">
        {(m) => (
          <div className="stack">
            <PageHeader
              breadcrumb={<Link to={path("/models")}>Models</Link>}
              title={
                <span className="mono">
                  {m.schema}.{m.name}
                </span>
              }
              subtitle={
                <>
                  <span className="chip chip-sm">{m.materialized}</span>
                  {m.unique_key?.length ? ` · key ${m.unique_key.join(", ")}` : ""}
                  {m.depends_on.length ? ` · depends on ${m.depends_on.join(", ")}` : ""}
                </>
              }
              actions={
                <>
                  <Link className="btn" to={`${path("/catalog")}/${encodeURIComponent(m.schema)}/${encodeURIComponent(m.name)}`}>
                    <Icon name="table" /> Table
                  </Link>
                  <button type="button" className="btn btn-primary" onClick={() => setRunning(true)}>
                    <Icon name="play" size={12} /> Run this model
                  </button>
                </>
              }
            />
            {m.compile_error ? <ErrorState error={new Error(m.compile_error)} title="The model does not compile" /> : null}
            <div className="tabs" role="tablist">
              <button type="button" role="tab" aria-selected={tab === "sql"} className={`tab${tab === "sql" ? " active" : ""}`} onClick={() => setTab("sql")}>
                SQL
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === "compiled"}
                className={`tab${tab === "compiled" ? " active" : ""}`}
                onClick={() => setTab("compiled")}
              >
                Compiled
              </button>
            </div>
            {tab === "sql" ? (
              <ModelSource path={m.path} />
            ) : (
              <pre className="code-block">{m.compiled_sql ?? "(not compiled)"}</pre>
            )}
            <RunSelectedDialog open={running} selected={[`${m.schema}.${m.name}`]} onClose={() => setRunning(false)} />
          </div>
        )}
      </QueryState>
    </div>
  );
}

function ModelSource({ path: file }: { path: string }) {
  const content = useFileContent(file);
  const save = useSaveFile();
  const [draft, setDraft] = useState<string | null>(null);
  const dirty = draft !== null && draft !== content.data?.content;
  const doSave = () => {
    if (draft === null) return;
    save.mutate({ path: file, content: draft, create: false }, { onSuccess: () => setDraft(null) });
  };
  if (content.error) return <ErrorState error={content.error} title={`Cannot open ${file}`} />;
  if (!content.data) return <Skeleton height={240} />;
  return (
    <div className="stack-sm">
      <div className="file-bar">
        <span className="mono small">{file}</span>
        {dirty ? <span className="chip chip-sm chip-warn">modified</span> : null}
        <span className="toolbar-spacer" />
        <button type="button" className="btn btn-sm btn-primary" disabled={!dirty || save.isPending} onClick={doSave} title="Ctrl/Cmd+S">
          <Icon name="save" size={12} /> Save
        </button>
      </div>
      {save.error ? (
        <div className="notice notice-error" role="alert">
          <pre className="notice-message">{errorMessage(save.error)}</pre>
        </div>
      ) : null}
      {save.data?.problems.length && !dirty ? (
        <div className="notice notice-warn" role="status">
          <pre className="notice-message">{save.data.problems.join("\n")}</pre>
        </div>
      ) : null}
      <div className="editor-panel panel model-editor">
        <Suspense fallback={<Skeleton height={240} />}>
          <CodeEditor path={file} value={draft ?? content.data.content} onChange={setDraft} onSave={doSave} />
        </Suspense>
      </div>
    </div>
  );
}
