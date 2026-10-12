/**
 * Pure helpers turning a plugin's settings JSON Schema (as produced by Pydantic) into
 * form fields and back into a settings object. No React here.
 */
import type { JsonSchema, JsonValue, PluginSettings } from "../api/types";

export const MASK = "***";
const SECRET_KEY = /(password|passwd|api[_-]?key|secret|token)/i;

/** Keys whose values are secrets: typed once, stored in `.env`, never shown again. */
export function isSecretKey(key: string): boolean {
  return SECRET_KEY.test(key);
}

export type ScalarKind = "string" | "number" | "integer" | "boolean" | "enum" | "secret";

export interface ScalarField {
  kind: ScalarKind;
  name: string;
  label: string;
  description: string | null;
  required: boolean;
  default: JsonValue | undefined;
  options: string[];
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
}

/** A list of small objects (e.g. `dashboards: [{title, path, description}]`). */
export interface ListField {
  kind: "list";
  name: string;
  label: string;
  description: string | null;
  required: boolean;
  columns: ScalarField[];
}

/** Anything the form cannot render natively is edited as JSON. */
export interface JsonField {
  kind: "json";
  name: string;
  label: string;
  description: string | null;
  required: boolean;
}

export type SchemaField = ScalarField | ListField | JsonField;

export type Row = Record<string, string | boolean>;
export type DraftValue = string | boolean | Row[];
export type Draft = Record<string, DraftValue>;

const ACRONYMS = new Set(["url", "api", "id", "ssl", "sql", "http", "https"]);

function humanize(name: string): string {
  const words = name
    .split(/[_\-\s]+/)
    .filter(Boolean)
    .map((word) => (ACRONYMS.has(word.toLowerCase()) ? word.toUpperCase() : word));
  const text = words.join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Follow `$ref` and unwrap `anyOf: [X, null]` (Pydantic's `X | None`). */
export function resolveSchema(schema: JsonSchema, root: JsonSchema): JsonSchema {
  let current = schema;
  for (let depth = 0; depth < 8; depth += 1) {
    if (current.$ref) {
      const name = current.$ref.replace(/^#\/\$defs\//, "");
      const target = root.$defs?.[name];
      if (!target) return current;
      current = { ...target, ...current, $ref: undefined };
      continue;
    }
    if (current.anyOf) {
      const options = current.anyOf.filter((option) => option.type !== "null");
      if (options.length !== 1 || !options[0]) return current;
      current = { ...options[0], ...current, anyOf: undefined };
      continue;
    }
    break;
  }
  return current;
}

function typeOf(schema: JsonSchema): string | undefined {
  if (Array.isArray(schema.type)) return schema.type.find((t) => t !== "null");
  return schema.type;
}

function scalarField(name: string, schema: JsonSchema, required: boolean): ScalarField | null {
  const type = typeOf(schema);
  let kind: ScalarKind;
  if (schema.enum && schema.enum.every((v) => typeof v === "string" || typeof v === "number")) kind = "enum";
  else if (type === "boolean") kind = "boolean";
  else if (type === "integer" || type === "number") kind = type;
  else if (type === "string") kind = isSecretKey(name) ? "secret" : "string";
  else return null;
  return {
    kind,
    name,
    // Pydantic titles are just the humanized key ("Api Key"); keep ours consistent
    label: humanize(name),
    description: schema.description ?? null,
    required,
    default: schema.default,
    options: (schema.enum ?? []).map(String),
    minimum: schema.minimum,
    maximum: schema.maximum,
    exclusiveMinimum: schema.exclusiveMinimum,
    exclusiveMaximum: schema.exclusiveMaximum,
  };
}

/** Form fields of an object schema, in declaration order. */
export function schemaFields(root: JsonSchema): SchemaField[] {
  const required = new Set(root.required ?? []);
  const fields: SchemaField[] = [];
  for (const [name, raw] of Object.entries(root.properties ?? {})) {
    const schema = resolveSchema(raw, root);
    const base = {
      name,
      label: humanize(name),
      description: schema.description ?? null,
      required: required.has(name),
    };
    const scalar = scalarField(name, schema, base.required);
    if (scalar) {
      fields.push(scalar);
      continue;
    }
    if (typeOf(schema) === "array" && schema.items) {
      const item = resolveSchema(schema.items, root);
      const itemRequired = new Set(item.required ?? []);
      const columns = Object.entries(item.properties ?? {}).map(([key, value]) =>
        scalarField(key, resolveSchema(value, root), itemRequired.has(key)),
      );
      if (typeOf(item) === "object" && columns.length > 0 && columns.every((c) => c !== null)) {
        fields.push({ ...base, kind: "list", columns: columns as ScalarField[] });
        continue;
      }
    }
    fields.push({ ...base, kind: "json" });
  }
  return fields;
}

function scalarDraft(field: ScalarField, value: JsonValue | undefined): string | boolean {
  if (field.kind === "boolean") {
    return typeof value === "boolean" ? value : field.default === true;
  }
  // a stored secret arrives masked ("***") or as a ${ENV} reference: never prefilled
  if (field.kind === "secret") return "";
  if (value === null || value === undefined) return "";
  return String(value);
}

/** Editable state for the current settings. */
export function initialDraft(fields: SchemaField[], settings: PluginSettings): Draft {
  const draft: Draft = {};
  for (const field of fields) {
    const value = settings[field.name];
    if (field.kind === "list") {
      const rows = Array.isArray(value) ? value : [];
      draft[field.name] = rows.map((row) => {
        const record = row !== null && typeof row === "object" && !Array.isArray(row) ? row : {};
        const out: Row = {};
        for (const column of field.columns) out[column.name] = scalarDraft(column, record[column.name]);
        return out;
      });
    } else if (field.kind === "json") {
      draft[field.name] = value === undefined || value === null ? "" : JSON.stringify(value, null, 2);
    } else {
      draft[field.name] = scalarDraft(field, value);
    }
  }
  return draft;
}

/** True when a secret already has a stored value on the server. */
export function hasStoredSecret(settings: PluginSettings, name: string): boolean {
  const value = settings[name];
  return typeof value === "string" && value !== "";
}

function scalarError(field: ScalarField, value: string | boolean | undefined, stored: boolean): string | null {
  if (field.kind === "boolean") return null;
  const text = typeof value === "string" ? value.trim() : "";
  if (text === "") {
    return field.required && !stored ? `${field.label} is required.` : null;
  }
  if (field.kind === "number" || field.kind === "integer") {
    const number = Number(text);
    if (!Number.isFinite(number)) return `${field.label} must be a number.`;
    if (field.kind === "integer" && !Number.isInteger(number)) return `${field.label} must be a whole number.`;
    if (field.minimum !== undefined && number < field.minimum) return `Must be at least ${field.minimum}.`;
    if (field.maximum !== undefined && number > field.maximum) return `Must be at most ${field.maximum}.`;
    if (field.exclusiveMinimum !== undefined && number <= field.exclusiveMinimum) {
      return `Must be greater than ${field.exclusiveMinimum}.`;
    }
    if (field.exclusiveMaximum !== undefined && number >= field.exclusiveMaximum) {
      return `Must be less than ${field.exclusiveMaximum}.`;
    }
  }
  if (field.kind === "enum" && !field.options.includes(text)) return "Pick one of the listed options.";
  return null;
}

/** Errors keyed by field name; list cells use `name.<row>.<column>`. */
export function validateDraft(fields: SchemaField[], draft: Draft, settings: PluginSettings): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const field of fields) {
    const value = draft[field.name];
    if (field.kind === "list") {
      const rows = Array.isArray(value) ? value : [];
      rows.forEach((row, index) => {
        for (const column of field.columns) {
          const error = scalarError(column, row[column.name], false);
          if (error) errors[`${field.name}.${index}.${column.name}`] = error;
        }
      });
    } else if (field.kind === "json") {
      const text = typeof value === "string" ? value.trim() : "";
      if (text === "") {
        if (field.required) errors[field.name] = `${field.label} is required.`;
        continue;
      }
      try {
        JSON.parse(text);
      } catch {
        errors[field.name] = "Not valid JSON.";
      }
    } else {
      const stored = field.kind === "secret" && hasStoredSecret(settings, field.name);
      const error = scalarError(field, Array.isArray(value) ? undefined : value, stored);
      if (error) errors[field.name] = error;
    }
  }
  return errors;
}

function scalarValue(field: ScalarField, value: string | boolean | undefined): JsonValue | undefined {
  if (field.kind === "boolean") return value === true;
  const text = typeof value === "string" ? value : "";
  if (field.kind === "secret") return text === "" ? undefined : text;
  if (text.trim() === "") return undefined;
  if (field.kind === "number" || field.kind === "integer") return Number(text);
  return text.trim();
}

/**
 * Settings to send. Empty optional values are left out (the server applies defaults);
 * an untouched secret is sent back masked so the server keeps the stored value.
 */
export function toSettings(fields: SchemaField[], draft: Draft, settings: PluginSettings): PluginSettings {
  const out: PluginSettings = {};
  for (const field of fields) {
    const value = draft[field.name];
    if (field.kind === "list") {
      const rows = Array.isArray(value) ? value : [];
      out[field.name] = rows.map((row) => {
        const record: Record<string, JsonValue> = {};
        for (const column of field.columns) {
          const cell = scalarValue(column, row[column.name]);
          if (cell !== undefined) record[column.name] = cell;
        }
        return record;
      });
    } else if (field.kind === "json") {
      const text = typeof value === "string" ? value.trim() : "";
      if (text !== "") out[field.name] = JSON.parse(text) as JsonValue;
    } else {
      const scalar = scalarValue(field, Array.isArray(value) ? undefined : value);
      if (scalar !== undefined) out[field.name] = scalar;
      else if (field.kind === "secret" && hasStoredSecret(settings, field.name)) out[field.name] = MASK;
    }
  }
  return out;
}

/**
 * Split a server validation message ("…invalid configuration\n  - url: Field required")
 * into per-field errors; lines that name no known field stay in `rest`.
 */
export function parseServerErrors(
  message: string,
  fields: SchemaField[],
): { byField: Record<string, string>; rest: string } {
  const names = new Set(fields.map((f) => f.name));
  const byField: Record<string, string> = {};
  const rest: string[] = [];
  for (const line of message.split("\n")) {
    const match = /^\s*-\s*([A-Za-z0-9_.-]+):\s*(.+)$/.exec(line);
    const key = match?.[1]?.split(".")[0];
    if (match && key && names.has(key)) {
      const detail = match[1] === key ? (match[2] ?? "") : `${match[1]}: ${match[2] ?? ""}`;
      byField[key] = byField[key] ? `${byField[key]}; ${detail}` : detail;
    } else if (line.trim()) {
      rest.push(line);
    }
  }
  return { byField, rest: Object.keys(byField).length > 0 ? "" : rest.join("\n") };
}
