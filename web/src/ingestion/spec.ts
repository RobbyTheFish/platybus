/**
 * Ingestion jobs ⇄ pipeline specs (pure, no React).
 *
 * An ingestion job is a pipeline with `extract` steps (`pipelines/<name>.yml`). The
 * editor works on a `JobDraft`; `buildSpec` turns it into the spec sent to
 * `PUT /pipelines/{name}`, keeping every part of an existing spec it does not edit
 * (seeds, transform, checks, vars, per-step retries and options).
 */

export const LOAD_MODES = ["full", "append", "incremental", "merge"] as const;
export type LoadMode = (typeof LOAD_MODES)[number];

export const MODE_HELP: Record<LoadMode, string> = {
  full: "Replace the table on every run.",
  append: "Insert every row read on each run.",
  incremental: "Insert rows whose cursor is above the last loaded value (upsert when a key is set).",
  merge: "Upsert every row on the key column(s).",
};

/** What a load reads: a table of a database, a query in its dialect, or a file path/glob. */
export type ObjectKind = "table" | "query" | "path";

export interface TableLoad {
  uid: number;
  kind: ObjectKind;
  /** Table `schema.table`, query text or path/glob — depending on `kind`. */
  object: string;
  into: string;
  mode: LoadMode;
  cursor: string;
  /** Key columns, comma separated. */
  key: string;
  format: "" | "csv" | "parquet" | "json";
  /** Keys of the original step this editor does not show (retries, options, name...). */
  extra: Record<string, unknown>;
}

export interface JobDraft {
  name: string;
  description: string;
  /** Connection the job reads from. */
  source: string;
  loads: TableLoad[];
  /** 5-field cron; "" = run on demand only. */
  schedule: string;
}

export type PipelineSpec = Record<string, unknown>;

export const PIPELINE_NAME = /^[a-z_][a-z0-9_]*$/;
const TARGET = /^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$/;
const COLUMN = /^[A-Za-z_][A-Za-z0-9_$]*$/;
const FILE_LIKE = /(\/|\\|\.(csv|tsv|parquet|json|jsonl|ndjson|txt|gz|zst)$|\*)/i;

let uid = 1;
export function nextUid(): number {
  return uid++;
}

/** A listed object of a connection: a file path or a `schema.table`. */
export function kindOfObject(object: string): ObjectKind {
  return FILE_LIKE.test(object) ? "path" : "table";
}

function identifier(text: string): string {
  let out = text.toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "");
  if (!out) out = "data";
  if (/^[0-9]/.test(out)) out = `t_${out}`;
  return out.slice(0, 63);
}

/** Default target of an object: `raw.<table>` (`public.orders` → `raw.orders`, `data/orders.csv` → `raw.orders`). */
export function defaultTarget(object: string, kind: ObjectKind, schema = "raw"): string {
  if (kind === "query") return `${schema}.query`;
  const last = object.split(/[/\\]/).filter(Boolean).pop() ?? object;
  const base = kind === "path" ? last.replace(/\*.*$/, "").replace(/\.[^.]*(\.(gz|zst))?$/i, "") : (last.split(".").pop() ?? last);
  return `${schema}.${identifier(base)}`;
}

export function newLoad(object: string, kind: ObjectKind = kindOfObject(object)): TableLoad {
  return {
    uid: nextUid(),
    kind,
    object,
    into: defaultTarget(object, kind),
    mode: "full",
    cursor: "",
    key: "",
    format: "",
    extra: {},
  };
}

export function emptyJob(source = ""): JobDraft {
  return { name: "", description: "", source, loads: [], schedule: "" };
}

function keys(text: string): string[] {
  return text
    .split(",")
    .map((k) => k.trim())
    .filter(Boolean);
}

/** Field errors of one load, keyed `into` / `object` / `cursor` / `key`. */
export function validateLoad(load: TableLoad): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!load.object.trim()) {
    errors.object = load.kind === "query" ? "Enter a query." : load.kind === "path" ? "Enter a path." : "Enter a table.";
  }
  if (!TARGET.test(load.into.trim())) errors.into = "Write the target as schema.table (letters, digits, underscores).";
  const cursor = load.cursor.trim();
  const keyList = keys(load.key);
  if (load.mode === "incremental" && !cursor) errors.cursor = "Incremental loads need a cursor column.";
  if ((load.mode === "full" || load.mode === "append") && cursor) {
    errors.cursor = `A cursor is only used with incremental or merge, not ${load.mode}.`;
  }
  if (cursor && !COLUMN.test(cursor)) errors.cursor = "Not a valid column name.";
  if (load.mode === "merge" && keyList.length === 0) errors.key = "Merge needs one or more key columns.";
  const badKey = keyList.find((k) => !COLUMN.test(k));
  if (badKey) errors.key = `“${badKey}” is not a valid column name.`;
  return errors;
}

/** Errors of the whole job: `name`, `source`, `loads`, `schedule`, `load.<uid>.<field>`. */
export function validateJob(job: JobDraft): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!job.name) errors.name = "Enter a name.";
  else if (job.name.length > 64) errors.name = "At most 64 characters.";
  else if (!PIPELINE_NAME.test(job.name)) errors.name = "Lowercase letters, digits and underscores; start with a letter.";
  if (!job.source) errors.source = "Pick a source.";
  if (job.loads.length === 0) errors.loads = "Select at least one table, query or path.";
  const targets = new Map<string, number>();
  for (const load of job.loads) {
    for (const [field, message] of Object.entries(validateLoad(load))) errors[`load.${load.uid}.${field}`] = message;
    const target = load.into.trim().toLowerCase();
    const other = targets.get(target);
    if (other !== undefined && !errors[`load.${load.uid}.into`]) {
      errors[`load.${load.uid}.into`] = "Two loads write this table.";
    }
    targets.set(target, load.uid);
  }
  if (job.schedule.trim() && job.schedule.trim().split(/\s+/).length !== 5) {
    errors.schedule = "A cron expression has 5 fields: minute hour day month weekday.";
  }
  return errors;
}

function stepOf(load: TableLoad, source: string): Record<string, unknown> {
  const step: Record<string, unknown> = { ...load.extra, from: source };
  delete step.table;
  delete step.query;
  delete step.path;
  delete step.format;
  delete step.cursor;
  delete step.key;
  step[load.kind] = load.object.trim();
  if (load.kind === "path" && load.format) step.format = load.format;
  step.into = load.into.trim();
  step.mode = load.mode;
  const cursor = load.cursor.trim();
  if (cursor && (load.mode === "incremental" || load.mode === "merge")) step.cursor = cursor;
  const keyList = keys(load.key);
  if (keyList.length > 0) step.key = keyList.length === 1 ? keyList[0] : keyList;
  return step;
}

/** The spec to `PUT`: the draft over the original spec (which may hold more than extracts). */
export function buildSpec(job: JobDraft, original: PipelineSpec = {}): PipelineSpec {
  const spec: PipelineSpec = { ...original, name: job.name };
  if (job.description.trim()) spec.description = job.description.trim();
  else delete spec.description;
  if (job.schedule.trim()) spec.schedule = job.schedule.trim().replace(/\s+/g, " ");
  else delete spec.schedule;
  spec.extract = job.loads.map((load) => stepOf(load, job.source));
  return spec;
}

/** Step keys the editor owns; everything else is kept as it was. */
const EDITED_KEYS = new Set(["from", "table", "query", "path", "format", "into", "mode", "cursor", "key"]);

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** Reopen a saved spec in the editor. */
export function parseSpec(spec: PipelineSpec): JobDraft {
  const steps = Array.isArray(spec.extract) ? (spec.extract as Record<string, unknown>[]) : [];
  const loads = steps.map((step): TableLoad => {
    const kind: ObjectKind = step.query ? "query" : step.path ? "path" : "table";
    const { format, into, mode, cursor, key } = step;
    const extra: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(step)) {
      if (!EDITED_KEYS.has(k)) extra[k] = v;
    }
    const keyList = Array.isArray(key) ? key.map(String) : key ? [String(key)] : [];
    const parsedMode = LOAD_MODES.includes(mode as LoadMode) ? (mode as LoadMode) : "full";
    return {
      uid: nextUid(),
      kind,
      object: text(step[kind]),
      into: text(into),
      mode: parsedMode,
      cursor: text(cursor),
      key: keyList.join(", "),
      format: format === "csv" || format === "parquet" || format === "json" ? format : "",
      extra,
    };
  });
  return {
    name: text(spec.name),
    description: text(spec.description),
    source: text(steps[0]?.from),
    loads,
    schedule: text(spec.schedule),
  };
}

export interface SchedulePreset {
  label: string;
  cron: string;
}

export const SCHEDULE_PRESETS: SchedulePreset[] = [
  { label: "On demand", cron: "" },
  { label: "Every 15 minutes", cron: "*/15 * * * *" },
  { label: "Hourly", cron: "0 * * * *" },
  { label: "Daily at 06:00", cron: "0 6 * * *" },
  { label: "Weekly, Monday 06:00", cron: "0 6 * * 1" },
];

/** Name of the preset matching a cron expression, or null for a custom one. */
export function presetOf(cron: string): SchedulePreset | null {
  const normalized = cron.trim().replace(/\s+/g, " ");
  return SCHEDULE_PRESETS.find((p) => p.cron === normalized) ?? null;
}

/** Ingestion jobs are the pipelines that extract data from sources. */
export function isIngestionJob(p: { steps: { extract: number } }): boolean {
  return p.steps.extract > 0;
}
