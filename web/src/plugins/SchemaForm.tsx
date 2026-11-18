import { useMemo, useState, type FormEvent } from "react";

import type { JsonSchema, PluginSettings } from "../api/types";
import { Field, SecretInput } from "../components/Field";
import { Icon } from "../components/Icon";
import { fieldAria } from "../lib/forms";
import {
  hasStoredSecret,
  initialDraft,
  parseServerErrors,
  schemaFields,
  toSettings,
  validateDraft,
  type Draft,
  type ListField,
  type Row,
  type ScalarField,
  type SchemaField,
} from "./schema";

function defaultHint(field: ScalarField): string | undefined {
  if (field.default === undefined || field.default === null || field.default === "") return undefined;
  return `${String(field.default)} (default)`;
}

function ScalarControl({
  field,
  id,
  value,
  stored,
  error,
  compact = false,
  onChange,
}: {
  field: ScalarField;
  id: string;
  value: string | boolean;
  stored: boolean;
  error?: string;
  /** Inside a list row: the label is the control's aria-label. */
  compact?: boolean;
  onChange: (value: string | boolean) => void;
}) {
  const aria = {
    ...fieldAria(id, { help: !compact && (field.description || field.kind === "secret"), error: !compact && error, required: field.required }),
    "aria-invalid": error ? (true as const) : undefined,
    "aria-label": compact ? field.label : undefined,
  };
  const text = typeof value === "string" ? value : "";
  if (field.kind === "boolean") {
    return <input {...aria} type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked)} />;
  }
  if (field.kind === "enum") {
    return (
      <select {...aria} className="input" value={text} onChange={(e) => onChange(e.target.value)}>
        {field.required && text ? null : <option value="">{defaultHint(field) ?? "(not set)"}</option>}
        {field.options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    );
  }
  if (field.kind === "secret") {
    return (
      <SecretInput
        {...aria}
        value={text}
        placeholder={stored ? "•••••••• stored — leave empty to keep" : undefined}
        onChange={onChange}
      />
    );
  }
  const numeric = field.kind === "number" || field.kind === "integer";
  return (
    <input
      {...aria}
      className="input"
      type="text"
      inputMode={numeric ? "decimal" : undefined}
      autoComplete="off"
      spellCheck={false}
      value={text}
      placeholder={compact ? field.label + (field.required ? " *" : "") : defaultHint(field)}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

function ListEditor({
  field,
  idPrefix,
  rows,
  errors,
  onChange,
}: {
  field: ListField;
  idPrefix: string;
  rows: Row[];
  errors: Record<string, string>;
  onChange: (rows: Row[]) => void;
}) {
  const blank = (): Row =>
    Object.fromEntries(field.columns.map((c) => [c.name, c.kind === "boolean" ? c.default === true : ""]));
  const singular = field.label.replace(/s$/, "").toLowerCase();
  return (
    <fieldset className="list-editor">
      <legend className="field-label">{field.label}</legend>
      {field.description ? <p className="field-help">{field.description}</p> : null}
      {rows.length === 0 ? <p className="muted small">No entries.</p> : null}
      {rows.map((row, index) => {
        const rowErrors = field.columns
          .map((column) => errors[`${field.name}.${index}.${column.name}`])
          .filter((e): e is string => Boolean(e));
        return (
          <div className="list-row" key={index} role="group" aria-label={`${field.label} ${index + 1}`}>
            <div className="list-cells">
              {field.columns.map((column) => (
                <ScalarControl
                  key={column.name}
                  compact
                  field={column}
                  id={`${idPrefix}-${field.name}-${index}-${column.name}`}
                  value={row[column.name] ?? ""}
                  stored={false}
                  error={errors[`${field.name}.${index}.${column.name}`]}
                  onChange={(value) =>
                    onChange(rows.map((r, i) => (i === index ? { ...r, [column.name]: value } : r)))
                  }
                />
              ))}
              {rowErrors.length > 0 ? (
                <p className="field-error" role="alert">
                  {rowErrors.join(" ")}
                </p>
              ) : null}
            </div>
            <button
              type="button"
              className="btn btn-ghost btn-icon"
              aria-label={`Remove ${singular} ${index + 1}`}
              onClick={() => onChange(rows.filter((_, i) => i !== index))}
            >
              <Icon name="trash" />
            </button>
          </div>
        );
      })}
      <div>
        <button type="button" className="btn btn-sm" onClick={() => onChange([...rows, blank()])}>
          <Icon name="plus" size={12} /> Add {singular}
        </button>
      </div>
    </fieldset>
  );
}

/**
 * The controls of a JSON-Schema form without a `<form>` or a submit button, for forms
 * whose state lives in a parent (the create-project wizard, the add-store dialog).
 * `errors` are the messages to show now, keyed like `validateDraft`.
 */
export function SchemaFields({
  idPrefix,
  fields,
  draft,
  settings = {},
  errors,
  onChange,
}: {
  idPrefix: string;
  fields: SchemaField[];
  draft: Draft;
  /** Current settings from the server (secrets masked); empty for a new object. */
  settings?: PluginSettings;
  errors: Record<string, string>;
  onChange: (name: string, value: Draft[string]) => void;
}) {
  return (
    <div className="form-grid">
      {fields.map((field) => {
        const id = `${idPrefix}-${field.name}`;
        const value = draft[field.name];
        if (field.kind === "list") {
          return (
            <div className="form-wide" key={field.name}>
              <ListEditor
                field={field}
                idPrefix={idPrefix}
                rows={Array.isArray(value) ? value : []}
                errors={errors}
                onChange={(rows) => onChange(field.name, rows)}
              />
              {errors[field.name] ? (
                <p className="field-error" role="alert">
                  {errors[field.name]}
                </p>
              ) : null}
            </div>
          );
        }
        const error = errors[field.name];
        if (field.kind === "json") {
          return (
            <div className="form-wide" key={field.name}>
              <Field id={id} label={field.label} required={field.required} help={field.description} error={error}>
                <textarea
                  {...fieldAria(id, { help: field.description, error, required: field.required })}
                  className="input textarea mono"
                  rows={4}
                  spellCheck={false}
                  value={typeof value === "string" ? value : ""}
                  onChange={(e) => onChange(field.name, e.target.value)}
                />
              </Field>
            </div>
          );
        }
        const stored = field.kind === "secret" && hasStoredSecret(settings, field.name);
        const help =
          field.kind === "secret" ? (
            <>
              {field.description ? `${field.description} ` : ""}
              {stored ? "A value is stored; type a new one to replace it." : "Stored in .env, never shown again."}
            </>
          ) : (
            field.description
          );
        return (
          <Field
            key={field.name}
            id={id}
            label={field.label}
            required={field.required}
            help={help}
            error={error}
            inline={field.kind === "boolean"}
          >
            <ScalarControl
              field={field}
              id={id}
              value={Array.isArray(value) ? "" : (value ?? "")}
              stored={stored}
              error={error}
              onChange={(next) => onChange(field.name, next)}
            />
          </Field>
        );
      })}
    </div>
  );
}

/**
 * Settings form generated from a JSON Schema (strings, numbers, booleans, enums,
 * secrets and lists of small objects; anything else is edited as JSON).
 */
export function SchemaForm({
  idPrefix,
  schema,
  settings,
  pending,
  serverError,
  saved,
  onSubmit,
}: {
  idPrefix: string;
  schema: JsonSchema;
  /** Current settings from the server (secrets masked). */
  settings: PluginSettings;
  pending: boolean;
  /** Message of a failed save (HTTP 400). */
  serverError?: string | null;
  saved?: boolean;
  onSubmit: (settings: PluginSettings) => void;
}) {
  const fields = useMemo(() => schemaFields(schema), [schema]);
  const [draft, setDraft] = useState<Draft>(() => initialDraft(fields, settings));
  const [submitted, setSubmitted] = useState(false);
  const [dirty, setDirty] = useState(false);

  const clientErrors = useMemo(() => validateDraft(fields, draft, settings), [fields, draft, settings]);
  const server = useMemo(
    () => (serverError && !dirty ? parseServerErrors(serverError, fields) : { byField: {}, rest: "" }),
    [serverError, dirty, fields],
  );
  const shown: Record<string, string> = { ...server.byField, ...(submitted ? clientErrors : {}) };

  const set = (name: string, value: Draft[string]) => {
    setDirty(true);
    setDraft((d) => ({ ...d, [name]: value }));
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (Object.keys(clientErrors).length > 0) return;
    setDirty(false);
    onSubmit(toSettings(fields, draft, settings));
  };

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <SchemaFields
        idPrefix={idPrefix}
        fields={fields}
        draft={draft}
        settings={settings}
        errors={shown}
        onChange={set}
      />
      {server.rest ? (
        <div className="notice notice-error" role="alert">
          <div className="notice-title">
            <Icon name="alert" /> Settings were not saved
          </div>
          <pre className="notice-message">{server.rest}</pre>
        </div>
      ) : null}
      <div className="form-actions">
        <button type="submit" className="btn btn-primary" disabled={pending}>
          {pending ? <span className="spinner spinner-xs" /> : null}
          Save settings
        </button>
        {saved && !dirty && !serverError ? (
          <span className="test-ok" role="status">
            <Icon name="check" size={12} /> Saved
          </span>
        ) : null}
      </div>
    </form>
  );
}
