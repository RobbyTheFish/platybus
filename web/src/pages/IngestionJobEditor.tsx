import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";

import { isApiError } from "../api/client";
import { useConnectionObjects, useConnections } from "../api/hooks/connections";
import { usePipeline, usePipelines, useRunPipeline, useSavePipeline } from "../api/hooks/pipelines";
import { useProjectPath } from "../api/project";
import type { PipelineDetail } from "../api/types";
import { Field } from "../components/Field";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { ErrorState, QueryState, Skeleton } from "../components/States";
import {
  buildSpec,
  emptyJob,
  LOAD_MODES,
  MODE_HELP,
  newLoad,
  parseSpec,
  presetOf,
  SCHEDULE_PRESETS,
  validateJob,
  type JobDraft,
  type ObjectKind,
  type PipelineSpec,
  type TableLoad,
} from "../ingestion/spec";
import { errorMessage } from "../lib/errors";
import { fieldAria } from "../lib/forms";

const SHOWN_OBJECTS = 300;

/** `extract.<n>: message` lines of a server validation error, by step index. */
function stepErrors(message: string): { byIndex: Record<number, string>; rest: string } {
  const byIndex: Record<number, string> = {};
  const rest: string[] = [];
  for (const line of message.split("\n")) {
    const match = /^\s*-\s*extract\.(\d+)(?:\.[\w.]+)?:\s*(.+)$/.exec(line);
    if (match) byIndex[Number(match[1])] = match[2]?.replace(/^Value error, /, "") ?? "";
    else if (line.trim()) rest.push(line);
  }
  return { byIndex, rest: rest.join("\n") };
}

function ObjectBrowser({
  source,
  selected,
  onToggle,
}: {
  source: string;
  selected: Set<string>;
  onToggle: (object: string) => void;
}) {
  const [input, setInput] = useState("");
  const [prefix, setPrefix] = useState("");
  const objects = useConnectionObjects(source, prefix);
  const list = objects.data?.objects ?? [];
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (input.trim() === prefix) void objects.refetch();
    else setPrefix(input.trim());
  };
  return (
    <div className="stack-sm">
      <form className="input-group" onSubmit={submit}>
        <input
          className="input input-sm mono"
          type="search"
          aria-label="Filter objects by prefix"
          placeholder="Prefix, e.g. public. or exports/2026/"
          value={input}
          onChange={(e) => setInput(e.target.value)}
        />
        <button type="submit" className="btn btn-sm" disabled={objects.isFetching}>
          {objects.isFetching ? <span className="spinner spinner-xs" /> : <Icon name="search" size={12} />} List
        </button>
      </form>
      {objects.error ? (
        <ErrorState error={objects.error} title="Could not list the source's objects" compact />
      ) : objects.data === undefined ? (
        <Skeleton height={80} />
      ) : list.length === 0 ? (
        <p className="muted small">{prefix ? `Nothing starts with “${prefix}”.` : "The source lists no objects."}</p>
      ) : (
        <>
          <ul className="object-list object-pick" aria-label="Source objects">
            {list.slice(0, SHOWN_OBJECTS).map((object) => (
              <li key={object}>
                <label className="check-row">
                  <input
                    type="checkbox"
                    aria-label={`Select ${object}`}
                    checked={selected.has(object)}
                    onChange={() => onToggle(object)}
                  />
                  <span className="mono">{object}</span>
                </label>
              </li>
            ))}
          </ul>
          {list.length > SHOWN_OBJECTS ? (
            <p className="muted small">
              Showing {SHOWN_OBJECTS} of {list.length}: narrow the prefix.
            </p>
          ) : null}
        </>
      )}
    </div>
  );
}

function LoadRow({
  load,
  index,
  errors,
  serverError,
  onChange,
  onRemove,
}: {
  load: TableLoad;
  index: number;
  errors: Record<string, string>;
  serverError?: string;
  onChange: (next: TableLoad) => void;
  onRemove: () => void;
}) {
  const id = `load-${load.uid}`;
  const err = (field: string) => errors[`load.${load.uid}.${field}`];
  const label = load.kind === "query" ? `query ${index + 1}` : load.object || `load ${index + 1}`;
  return (
    <div className="load-row panel" aria-label={`Load ${label}`} role="group">
      <div className="load-grid">
        <Field id={`${id}-object`} label={load.kind === "query" ? "Query" : load.kind === "path" ? "Path" : "Table"} error={err("object")}>
          {load.kind === "query" ? (
            <textarea
              {...fieldAria(`${id}-object`, { error: err("object") })}
              className="input textarea mono"
              rows={2}
              value={load.object}
              onChange={(e) => onChange({ ...load, object: e.target.value })}
            />
          ) : (
            <input
              {...fieldAria(`${id}-object`, { error: err("object") })}
              className="input input-sm mono"
              value={load.object}
              onChange={(e) => onChange({ ...load, object: e.target.value })}
            />
          )}
        </Field>
        <Field id={`${id}-into`} label="Target table" error={err("into")}>
          <input
            {...fieldAria(`${id}-into`, { error: err("into") })}
            className="input input-sm mono"
            value={load.into}
            onChange={(e) => onChange({ ...load, into: e.target.value })}
          />
        </Field>
        <Field id={`${id}-mode`} label="Mode" help={MODE_HELP[load.mode]}>
          <select
            {...fieldAria(`${id}-mode`, { help: true })}
            className="input input-sm"
            value={load.mode}
            onChange={(e) => {
              const mode = e.target.value as TableLoad["mode"];
              // a cursor only makes sense for incremental and merge loads
              onChange({ ...load, mode, cursor: mode === "full" || mode === "append" ? "" : load.cursor });
            }}
          >
            {LOAD_MODES.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </Field>
        {load.mode === "incremental" || load.mode === "merge" ? (
          <Field id={`${id}-cursor`} label="Cursor column" required={load.mode === "incremental"} error={err("cursor")}>
            <input
              {...fieldAria(`${id}-cursor`, { error: err("cursor"), required: load.mode === "incremental" })}
              className="input input-sm mono"
              placeholder="updated_at"
              value={load.cursor}
              onChange={(e) => onChange({ ...load, cursor: e.target.value })}
            />
          </Field>
        ) : null}
        {load.mode !== "full" ? (
          <Field
            id={`${id}-key`}
            label="Key column(s)"
            required={load.mode === "merge"}
            error={err("key")}
            help={load.mode === "merge" ? undefined : "Optional: upsert on these columns."}
          >
            <input
              {...fieldAria(`${id}-key`, { error: err("key"), required: load.mode === "merge", help: load.mode !== "merge" })}
              className="input input-sm mono"
              placeholder="id"
              value={load.key}
              onChange={(e) => onChange({ ...load, key: e.target.value })}
            />
          </Field>
        ) : null}
        {load.kind === "path" ? (
          <Field id={`${id}-format`} label="Format">
            <select
              id={`${id}-format`}
              className="input input-sm"
              value={load.format}
              onChange={(e) => onChange({ ...load, format: e.target.value as TableLoad["format"] })}
            >
              <option value="">from the extension</option>
              <option value="csv">csv</option>
              <option value="parquet">parquet</option>
              <option value="json">json</option>
            </select>
          </Field>
        ) : null}
      </div>
      <button
        type="button"
        className="btn btn-sm btn-ghost btn-icon load-remove"
        aria-label={`Remove ${label}`}
        title="Remove"
        onClick={onRemove}
      >
        <Icon name="trash" size={12} />
      </button>
      {serverError ? (
        <p className="field-error" role="alert">
          {serverError}
        </p>
      ) : null}
    </div>
  );
}

function Editor({
  original,
  existing,
  justSaved = false,
}: {
  original: PipelineDetail | null;
  existing: Set<string>;
  /** Opened right after the job was created. */
  justSaved?: boolean;
}) {
  const connections = useConnections();
  const save = useSavePipeline();
  const run = useRunPipeline();
  const navigate = useNavigate();
  const path = useProjectPath();
  const [job, setJob] = useState<JobDraft>(() => (original?.spec ? parseSpec(original.spec) : emptyJob()));
  const [submitted, setSubmitted] = useState(false);
  const [saved, setSaved] = useState<PipelineDetail | null>(justSaved ? original : null);
  const editing = original !== null;

  // a new job starts on the only source there is
  useEffect(() => {
    const only = connections.data?.length === 1 ? connections.data[0] : undefined;
    if (!editing && !job.source && only) setJob((j) => ({ ...j, source: only.name }));
  }, [connections.data, editing, job.source]);

  const errors = useMemo(() => {
    const e = validateJob(job);
    if (!editing && job.name && existing.has(job.name)) e.name = "A pipeline with this name exists: pick another name.";
    return e;
  }, [job, editing, existing]);
  const shown = submitted ? errors : {};
  const server = save.error ? stepErrors(errorMessage(save.error)) : { byIndex: {}, rest: "" };
  const preset = presetOf(job.schedule);
  const [customSchedule, setCustomSchedule] = useState(() => preset === null);

  const selected = new Set(job.loads.filter((l) => l.kind !== "query").map((l) => l.object));
  const toggle = (object: string) =>
    setJob((j) =>
      selected.has(object)
        ? { ...j, loads: j.loads.filter((l) => l.object !== object || l.kind === "query") }
        : { ...j, loads: [...j.loads, newLoad(object)] },
    );
  const addManual = (kind: ObjectKind) => setJob((j) => ({ ...j, loads: [...j.loads, { ...newLoad("", kind), into: kind === "query" ? "raw.query" : "raw." }] }));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    setSaved(null);
    if (Object.keys(errors).length > 0) return;
    const spec = buildSpec(job, (original?.spec as PipelineSpec | null | undefined) ?? {});
    save.mutate(
      { name: job.name, spec },
      {
        onSuccess: (detail) => {
          setSaved(detail);
          if (!editing) navigate(path(`/ingestion/${encodeURIComponent(detail.name)}/edit`), { replace: true, state: { saved: true } });
        },
      },
    );
  };

  const source = connections.data?.find((c) => c.name === job.source);

  return (
    <form className="stack-lg" onSubmit={submit} noValidate>
      <section className="stack">
        <h2 className="section-title">1. Source</h2>
        <QueryState query={connections} feature="Connections">
          {(list) =>
            list.length === 0 ? (
              <div className="notice notice-warn" role="status">
                <div className="notice-title">
                  <Icon name="alert" /> This project has no sources yet
                </div>
                <p className="notice-text">
                  <Link to={path("/sources")}>Add a source</Link> first: a database, an object store or a folder of files.
                </p>
              </div>
            ) : (
              <div className="form-grid">
                <Field id="job-source" label="Read from" required error={shown.source}>
                  <select
                    {...fieldAria("job-source", { error: shown.source, required: true })}
                    className="input"
                    value={job.source}
                    disabled={editing}
                    onChange={(e) => setJob((j) => ({ ...j, source: e.target.value, loads: [] }))}
                  >
                    <option value="">Pick a source…</option>
                    {list.map((c) => (
                      <option key={c.name} value={c.name}>
                        {c.name} ({c.scheme})
                      </option>
                    ))}
                  </select>
                </Field>
                {source ? <p className="muted small mono url-wrap self-end">{source.url}</p> : null}
              </div>
            )
          }
        </QueryState>
      </section>

      {job.source ? (
        <section className="stack">
          <h2 className="section-title">2. Tables and files</h2>
          <ObjectBrowser source={job.source} selected={selected} onToggle={toggle} />
          <div className="row-actions wrap-actions">
            <button type="button" className="btn btn-sm" onClick={() => addManual("query")}>
              <Icon name="sql" size={12} /> Add a query
            </button>
            <button type="button" className="btn btn-sm" onClick={() => addManual("path")}>
              <Icon name="file" size={12} /> Add a path or glob
            </button>
            <button type="button" className="btn btn-sm" onClick={() => addManual("table")}>
              <Icon name="table" size={12} /> Add a table by name
            </button>
          </div>
          {shown.loads ? (
            <p className="field-error" role="alert">
              {shown.loads}
            </p>
          ) : null}
          {job.loads.length > 0 ? (
            <div className="stack-sm">
              <h3 className="group-title">
                {job.loads.length} load{job.loads.length === 1 ? "" : "s"} — one target table each
              </h3>
              {job.loads.map((load, i) => (
                <LoadRow
                  key={load.uid}
                  load={load}
                  index={i}
                  errors={shown}
                  serverError={server.byIndex[i]}
                  onChange={(next) => setJob((j) => ({ ...j, loads: j.loads.map((l) => (l.uid === load.uid ? next : l)) }))}
                  onRemove={() => setJob((j) => ({ ...j, loads: j.loads.filter((l) => l.uid !== load.uid) }))}
                />
              ))}
            </div>
          ) : null}
        </section>
      ) : null}

      <section className="stack">
        <h2 className="section-title">3. Schedule</h2>
        <div className="form-grid">
          <Field id="job-schedule-preset" label="Runs">
            <select
              id="job-schedule-preset"
              className="input"
              value={customSchedule ? "custom" : (preset?.cron ?? "")}
              onChange={(e) => {
                if (e.target.value === "custom") {
                  setCustomSchedule(true);
                  return;
                }
                setCustomSchedule(false);
                setJob((j) => ({ ...j, schedule: e.target.value }));
              }}
            >
              {SCHEDULE_PRESETS.map((p) => (
                <option key={p.label} value={p.cron}>
                  {p.label}
                </option>
              ))}
              <option value="custom">Custom (cron)…</option>
            </select>
          </Field>
          {customSchedule ? (
            <Field id="job-schedule" label="Cron expression" error={shown.schedule} help="minute hour day month weekday, UTC">
              <input
                {...fieldAria("job-schedule", { error: shown.schedule, help: true })}
                className="input mono"
                placeholder="0 */2 * * *"
                value={job.schedule}
                onChange={(e) => setJob((j) => ({ ...j, schedule: e.target.value }))}
              />
            </Field>
          ) : null}
        </div>
      </section>

      <section className="stack">
        <h2 className="section-title">4. Name</h2>
        <div className="form-grid">
          <Field
            id="job-name"
            label="Job name"
            required
            error={shown.name}
            help={
              <>
                Saved as <code>pipelines/{job.name || "name"}.yml</code>.
              </>
            }
          >
            <input
              {...fieldAria("job-name", { error: shown.name, required: true, help: true })}
              className="input mono"
              autoComplete="off"
              spellCheck={false}
              placeholder={job.source ? `load_${job.source}` : "load_orders"}
              value={job.name}
              readOnly={editing}
              onChange={(e) => setJob((j) => ({ ...j, name: e.target.value }))}
            />
          </Field>
          <Field id="job-description" label="Description">
            <input
              id="job-description"
              className="input"
              value={job.description}
              onChange={(e) => setJob((j) => ({ ...j, description: e.target.value }))}
            />
          </Field>
        </div>
      </section>

      {save.error ? (
        <div className="notice notice-error" role="alert">
          <div className="notice-title">
            <Icon name="alert" /> The job was not saved
          </div>
          <pre className="notice-message">
            {server.rest || (Object.keys(server.byIndex).length ? "Fix the loads marked above." : errorMessage(save.error))}
          </pre>
        </div>
      ) : null}
      {saved ? (
        <div className="notice notice-ok" role="status">
          <div className="notice-title">
            <Icon name="check" /> Saved <span className="mono">{saved.path}</span>
          </div>
          {saved.next_run_at ? <p className="notice-text">Next scheduled run: {saved.next_run_at}</p> : null}
        </div>
      ) : null}
      {run.error ? <ErrorState error={run.error} title="Could not start the run" compact /> : null}

      <div className="wizard-actions">
        <Link className="btn" to={path("/ingestion")}>
          Cancel
        </Link>
        <span className="toolbar-spacer" />
        {editing || saved ? (
          <button
            type="button"
            className="btn"
            disabled={run.isPending}
            onClick={() =>
              run.mutate(
                { name: job.name },
                { onSuccess: (accepted) => navigate(path(`/runs/${encodeURIComponent(accepted.run_id)}`)) },
              )
            }
          >
            <Icon name="play" size={12} /> Run now
          </button>
        ) : null}
        <button type="submit" className="btn btn-primary" disabled={save.isPending}>
          {save.isPending ? <span className="spinner spinner-xs" /> : <Icon name="save" size={12} />}
          {editing ? "Save changes" : "Create job"}
        </button>
      </div>
    </form>
  );
}

/** `/ingestion/new` and `/ingestion/:name/edit`: build an ingestion job (a pipeline with extracts). */
export function IngestionJobEditor() {
  const { name } = useParams();
  const pipeline = usePipeline(name);
  const pipelines = usePipelines();
  const path = useProjectPath();
  const location = useLocation();
  const justSaved = (location.state as { saved?: boolean } | null)?.saved === true;
  const existing = new Set((pipelines.data ?? []).map((p) => p.name));
  const notFound = isApiError(pipeline.error) && pipeline.error.status === 404;
  return (
    <div className="page page-narrow">
      <PageHeader
        breadcrumb={<Link to={path("/ingestion")}>Ingestion jobs</Link>}
        title={name ? <span className="mono">{name}</span> : "New ingestion job"}
        subtitle="Pick a source, the tables or files to copy, how each one loads and when the job runs."
        actions={
          name ? (
            <Link className="btn btn-sm" to={`${path("/files")}?path=${encodeURIComponent(`pipelines/${name}.yml`)}`}>
              <Icon name="file" size={12} /> Edit YAML
            </Link>
          ) : null
        }
      />
      {name ? (
        notFound ? (
          <ErrorState error={pipeline.error} title="No such ingestion job" />
        ) : (
          <QueryState query={pipeline}>
            {(detail) =>
              detail.spec ? (
                <Editor key={detail.name} original={detail} existing={existing} justSaved={justSaved} />
              ) : (
                <ErrorState
                  error={new Error(detail.error ?? "The pipeline spec cannot be read.")}
                  title="This job cannot be edited here — fix its YAML in Files"
                />
              )
            }
          </QueryState>
        )
      ) : (
        <Editor original={null} existing={existing} />
      )}
    </div>
  );
}
