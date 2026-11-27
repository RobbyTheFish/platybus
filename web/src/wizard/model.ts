/** Pure logic of the create-project wizard (no React). */
import { isApiError } from "../api/client";
import type { ConnectorField } from "../api/connections";
import type { ConnectorValues, JsonSchema, ProjectCreate, ServiceCatalog, StoreType, TransformType } from "../api/types";
import { toPayloadValues } from "../connections/form";
import { isSecretKey, schemaFields, toSettings, type Draft, type Row, type SchemaField } from "../plugins/schema";
import { storeFields, storeSettings, type StoreDraft } from "../stores/model";

export const STEPS = ["basics", "store", "transform", "ingestion", "review"] as const;
export type Step = (typeof STEPS)[number];

export const STEP_TITLES: Record<Step, string> = {
  basics: "Basics",
  store: "Store",
  transform: "Transform",
  ingestion: "Ingestion",
  review: "Review",
};

/** Same rule as the server: 3–63 chars, lowercase letters, digits, hyphens. */
export const PROJECT_ID_PATTERN = /^[a-z][a-z0-9-]{1,61}[a-z0-9]$/;

export function validateProjectId(id: string): string | null {
  if (!id) return "Enter a project id.";
  if (id.length < 3) return "At least 3 characters.";
  if (id.length > 63) return "At most 63 characters.";
  if (!/^[a-z]/.test(id)) return "Start with a lowercase letter.";
  if (/-$/.test(id)) return "Cannot end with a hyphen.";
  if (!PROJECT_ID_PATTERN.test(id)) return "Use lowercase letters, digits and hyphens only.";
  return null;
}

/** "My Shop 2026!" → "my-shop-2026" (a valid id when possible, "" otherwise). */
export function suggestId(title: string): string {
  let id = title
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^[^a-z]+/, "")
    .slice(0, 63)
    .replace(/-+$/, "");
  if (id.length > 0 && id.length < 3) id = `${id}-project`.slice(0, 63);
  return id;
}

export interface LabelRow {
  key: string;
  value: string;
}

export function labelsOf(rows: LabelRow[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of rows) if (row.key.trim()) out[row.key.trim()] = row.value.trim();
  return out;
}

export function labelErrors(rows: LabelRow[]): Record<number, string> {
  const errors: Record<number, string> = {};
  const seen = new Set<string>();
  rows.forEach((row, i) => {
    const key = row.key.trim();
    if (!key && row.value.trim()) errors[i] = "A label needs a key.";
    else if (key && seen.has(key)) errors[i] = `Duplicate key “${key}”.`;
    if (key) seen.add(key);
  });
  return errors;
}

export interface SourceDraft {
  /** Local id of the row (not sent). */
  uid: number;
  name: string;
  connector: string;
  description: string;
  values: ConnectorValues;
  sandbox: boolean;
}

export interface DatasetDraft {
  name: string;
  schema: string;
  options: Draft;
}

export interface WizardState {
  title: string;
  id: string;
  /** The id was typed by the user: stop suggesting it from the title. */
  idEdited: boolean;
  description: string;
  labels: LabelRow[];
  template: string;
  store: StoreDraft | null;
  transform: string | null;
  sources: SourceDraft[];
  dataset: DatasetDraft | null;
}

export const EMPTY_STATE: WizardState = {
  title: "",
  id: "",
  idEdited: false,
  description: "",
  labels: [],
  template: "empty",
  store: null,
  transform: null,
  sources: [],
  dataset: null,
};

/** Engines a store type can run; `null` transforms = every engine. */
export function compatibleTransforms(type: StoreType | undefined, transforms: TransformType[]): TransformType[] {
  if (!type || type.transforms == null) return transforms;
  const allowed = new Set(type.transforms);
  return transforms.filter((t) => allowed.has(t.name));
}

/** Keep the chosen engine if the store supports it, otherwise the first one it does. */
export function pickTransform(current: string | null, type: StoreType | undefined, transforms: TransformType[]): string | null {
  const ok = compatibleTransforms(type, transforms);
  if (current && ok.some((t) => t.name === current)) return current;
  return ok[0]?.name ?? null;
}

function valuesOf(source: SourceDraft, catalog: ServiceCatalog): ConnectorValues {
  const connector = catalog.connectors.find((c) => c.key === source.connector);
  return connector ? toPayloadValues(connector, source.values) : source.values;
}

export function buildCreateRequest(
  state: WizardState,
  catalog: ServiceCatalog,
  datasetFields: SchemaField[],
): ProjectCreate {
  const type = catalog.stores.find((t) => t.key === state.store?.type);
  const body: ProjectCreate = {
    id: state.id,
    title: state.title.trim() || null,
    description: state.description.trim() || null,
    labels: labelsOf(state.labels),
    template: state.template === "demo" ? "demo" : "empty",
    store: state.store
      ? {
          name: state.store.name,
          type: state.store.type,
          settings: storeSettings(type, state.store),
          sandbox: state.store.sandbox && Boolean(type?.sandbox),
        }
      : null,
    transform: state.transform,
    sources: state.sources.map((s) => ({
      name: s.name,
      connector: s.connector,
      values: s.sandbox ? {} : valuesOf(s, catalog),
      description: s.description.trim() || null,
      sandbox: s.sandbox,
    })),
    dataset: state.dataset
      ? {
          name: state.dataset.name,
          schema: state.dataset.schema.trim() || null,
          options: toSettings(datasetFields, state.dataset.options, {}),
        }
      : null,
  };
  return body;
}

// --------------------------------------------------------------------------- draft

/** sessionStorage key of the wizard draft (kept across reloads of the same tab). */
export const DRAFT_KEY = "platybus.newProject.draft";
const DRAFT_VERSION = 1;
const SECRET_TEXT = /(password|passwd|api[_-]?key|secret|token)/i;

function isSecretConnectorField(field: ConnectorField): boolean {
  return field.secret || field.kind === "password" || isSecretKey(field.name);
}

/** Settings of a schema form without secrets (secret scalars, secret list columns, JSON mentioning one). */
function publicDraft(fields: SchemaField[], draft: Draft): Draft {
  const known = new Map(fields.map((f) => [f.name, f]));
  const out: Draft = {};
  for (const [name, value] of Object.entries(draft)) {
    const field = known.get(name);
    if (isSecretKey(name) || field?.kind === "secret") continue;
    if (field?.kind === "json" && typeof value === "string" && SECRET_TEXT.test(value)) continue;
    if (Array.isArray(value)) {
      const columns = new Map(field?.kind === "list" ? field.columns.map((c) => [c.name, c]) : []);
      out[name] = value.map((row) => {
        const clean: Row = {};
        for (const [key, cell] of Object.entries(row)) {
          if (isSecretKey(key) || columns.get(key)?.kind === "secret") continue;
          clean[key] = cell;
        }
        return clean;
      });
      continue;
    }
    out[name] = value;
  }
  return out;
}

/**
 * The wizard state as it may be stored: every secret (password fields, secret settings,
 * connector fields marked secret) is left out; the user types those again.
 */
export function publicState(state: WizardState, catalog: ServiceCatalog): WizardState {
  const storeType = catalog.stores.find((t) => t.key === state.store?.type);
  const dataset = catalog.datasets.find((d) => d.key === state.dataset?.name);
  const datasetSchema = dataset?.options_schema ? schemaFields(dataset.options_schema as JsonSchema) : [];
  return {
    ...state,
    labels: state.labels.map((l) => ({ ...l })),
    store: state.store ? { ...state.store, settings: publicDraft(storeFields(storeType), state.store.settings) } : null,
    sources: state.sources.map((source) => {
      const connector = catalog.connectors.find((c) => c.key === source.connector);
      const secret = new Set((connector?.fields ?? []).filter(isSecretConnectorField).map((f) => f.name));
      const values: ConnectorValues = {};
      for (const [name, value] of Object.entries(source.values)) {
        if (!secret.has(name) && !isSecretKey(name)) values[name] = value;
      }
      return { ...source, values };
    }),
    dataset: state.dataset ? { ...state.dataset, options: publicDraft(datasetSchema, state.dataset.options) } : null,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** Save the draft without secrets; storage may be unavailable (private mode, quota): ignored. */
export function saveDraft(state: WizardState, catalog: ServiceCatalog): void {
  try {
    sessionStorage.setItem(DRAFT_KEY, JSON.stringify({ version: DRAFT_VERSION, state: publicState(state, catalog) }));
  } catch {
    // not persisted: the wizard still works
  }
}

export function clearDraft(): void {
  try {
    sessionStorage.removeItem(DRAFT_KEY);
  } catch {
    // nothing stored
  }
}

/**
 * The stored draft, checked against the catalog (store types, connectors and datasets
 * that are no longer installed are dropped), or `null`.
 */
export function loadDraft(catalog: ServiceCatalog): WizardState | null {
  let raw: string | null;
  try {
    raw = sessionStorage.getItem(DRAFT_KEY);
  } catch {
    return null;
  }
  if (!raw) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!isRecord(parsed) || parsed.version !== DRAFT_VERSION || !isRecord(parsed.state)) return null;
  const s = parsed.state;
  const str = (v: unknown, fallback = ""): string => (typeof v === "string" ? v : fallback);
  const labels = Array.isArray(s.labels)
    ? s.labels.filter(isRecord).map((l) => ({ key: str(l.key), value: str(l.value) }))
    : [];
  let store: StoreDraft | null = null;
  if (isRecord(s.store) && isRecord(s.store.settings)) {
    const type = str(s.store.type);
    if (catalog.stores.some((t) => t.key === type)) {
      store = { type, name: str(s.store.name), settings: s.store.settings as Draft, sandbox: s.store.sandbox === true };
    }
  }
  const sources: SourceDraft[] = Array.isArray(s.sources)
    ? s.sources
        .filter(isRecord)
        .filter((src) => catalog.connectors.some((c) => c.key === src.connector) && isRecord(src.values))
        .map((src) => ({
          uid: typeof src.uid === "number" ? src.uid : 0,
          name: str(src.name),
          connector: str(src.connector),
          description: str(src.description),
          values: src.values as ConnectorValues,
          sandbox: src.sandbox === true,
        }))
    : [];
  let dataset: DatasetDraft | null = null;
  if (isRecord(s.dataset) && isRecord(s.dataset.options)) {
    const name = str(s.dataset.name);
    if (catalog.datasets.some((d) => d.key === name)) {
      dataset = { name, schema: str(s.dataset.schema), options: s.dataset.options as Draft };
    }
  }
  return {
    title: str(s.title),
    id: str(s.id),
    idEdited: s.idEdited === true,
    description: str(s.description),
    labels,
    template: str(s.template, EMPTY_STATE.template),
    store,
    transform: typeof s.transform === "string" ? s.transform : null,
    sources,
    dataset,
  };
}

/** The wizard step a failed create request belongs to (where its message is shown). */
export function errorStep(error: unknown): Step {
  if (!isApiError(error)) return "review";
  const message = error.message.toLowerCase();
  if (error.code === "already_exists" || /^(id|title|description|labels|template)\b/.test(message)) return "basics";
  if (/^sources\b|connector|source /.test(message)) return "ingestion";
  if (/^dataset\b|dataset/.test(message)) return "ingestion";
  if (/^transform\b|transform engine/.test(message)) return "transform";
  if (/^store\b|store|catalog|storage/.test(message) || error.code === "catalog_error") return "store";
  return "review";
}
