/**
 * Store types and store drafts (no React): what the create-project wizard and the
 * "add store" dialog send, rendered from the service catalog (`/api/services`).
 */
import type { JsonSchema, PluginSettings, Store, StoreCategory, StoreType } from "../api/types";
import { validateConnectionName } from "../connections/form";
import { quoteIdent } from "../lib/format";
import { initialDraft, parseServerErrors, schemaFields, toSettings, validateDraft, type Draft, type SchemaField } from "../plugins/schema";

export interface StoreDraft {
  type: string;
  /** Store name = its catalog name in SQL (`name.schema.table`). */
  name: string;
  settings: Draft;
  sandbox: boolean;
}

export const CATEGORY_TITLES: Record<StoreCategory, { title: string; text: string }> = {
  lakehouse: { title: "Lakehouse", text: "Open table formats on object storage: files you own, any engine can read." },
  warehouse: { title: "Warehouse", text: "A database that stores and queries the tables itself." },
};

export function categoryTitle(category: string): string {
  return CATEGORY_TITLES[category as StoreCategory]?.title ?? category;
}

export function storeFields(type: StoreType | undefined): SchemaField[] {
  if (!type?.settings_schema) return [];
  return schemaFields(type.settings_schema as JsonSchema);
}

export function newStoreDraft(type: StoreType, name: string): StoreDraft {
  return { type: type.key, name, settings: initialDraft(storeFields(type), {}), sandbox: false };
}

/** Client-side problems, keyed `name` or the settings field name. */
export function validateStore(type: StoreType | undefined, draft: StoreDraft): Record<string, string> {
  const errors: Record<string, string> = {};
  const nameError = validateConnectionName(draft.name);
  if (nameError) errors.name = nameError;
  if (type && !(draft.sandbox && type.sandbox)) Object.assign(errors, validateDraft(storeFields(type), draft.settings, {}));
  return errors;
}

/** Settings as sent to the server (the sandbox preset replaces them on the server). */
export function storeSettings(type: StoreType | undefined, draft: StoreDraft): PluginSettings {
  if (!type || (draft.sandbox && type.sandbox)) return {};
  return toSettings(storeFields(type), draft.settings, {});
}

/** Field errors of a server message ("store lake: invalid configuration\n  - path: ..."). */
export function storeServerErrors(type: StoreType | undefined, message: string): { byField: Record<string, string>; rest: string } {
  return parseServerErrors(message, storeFields(type));
}

/** Plain-language names of store capabilities: [has it, lacks it]. */
const CAPABILITY_LABELS: Record<string, [string, string]> = {
  snapshots: ["Snapshots & time travel", "No snapshots"],
  merge: ["Merge (upsert)", "No merge"],
  views: ["Views", "No views"],
  replace_table: ["Replace tables", "No table replace"],
};

export function capabilityLabel(key: string, value: boolean): string {
  const known = CAPABILITY_LABELS[key];
  if (known) return value ? known[0] : known[1];
  const text = key.replace(/_/g, " ");
  return value ? text.charAt(0).toUpperCase() + text.slice(1) : `No ${text}`;
}

/**
 * How a table of `store` is written in SQL: the primary store is the default catalog,
 * every other store is addressed as `store.schema.table`.
 */
export function qualifiedName(store: Store | undefined, schema: string, table: string): string {
  const base = `${quoteIdent(schema)}.${quoteIdent(table)}`;
  return store && !store.primary ? `${quoteIdent(store.name)}.${base}` : base;
}
