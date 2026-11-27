import { useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router";

import { useLoadDataset } from "../api/hooks/datasets";
import { useServices } from "../api/hooks/hub";
import { useStores } from "../api/hooks/stores";
import { useProjectPath } from "../api/project";
import type { Dataset, DatasetResult, JsonSchema } from "../api/types";
import { Field } from "../components/Field";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, QueryState } from "../components/States";
import { errorMessage } from "../lib/errors";
import { formatMs, formatNumber, quoteIdent } from "../lib/format";
import { SchemaFields } from "../plugins/SchemaForm";
import { initialDraft, parseServerErrors, schemaFields, toSettings, validateDraft, type Draft } from "../plugins/schema";

function DatasetCard({ dataset, primary }: { dataset: Dataset; primary: string | undefined }) {
  const load = useLoadDataset();
  const path = useProjectPath();
  const fields = useMemo(
    () => (dataset.options_schema ? schemaFields(dataset.options_schema as JsonSchema) : []),
    [dataset.options_schema],
  );
  const [open, setOpen] = useState(false);
  const [schema, setSchema] = useState("");
  const [draft, setDraft] = useState<Draft>(() => initialDraft(fields, {}));
  const [submitted, setSubmitted] = useState(false);
  const [result, setResult] = useState<DatasetResult | null>(null);
  const errors = validateDraft(fields, draft, {});
  const server = load.error ? parseServerErrors(errorMessage(load.error), fields) : { byField: {}, rest: "" };
  const id = `ds-${dataset.key}`;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    setResult(null);
    if (Object.keys(errors).length > 0) return;
    load.mutate(
      {
        name: dataset.key,
        request: { name: dataset.key, schema: schema.trim() || null, options: toSettings(fields, draft, {}) },
      },
      { onSuccess: setResult },
    );
  };

  return (
    <section className="panel stack" aria-label={dataset.title}>
      <div className="wizard-head">
        <span className="strong">{dataset.title}</span>
        <span className="chip chip-sm">{dataset.key}</span>
        <span className="chip chip-sm">{dataset.size}</span>
        <span className="toolbar-spacer" />
        <button type="button" className="btn btn-sm" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          {open ? "Close" : "Load…"}
        </button>
      </div>
      <p className="small">{dataset.description}</p>
      <p className="muted small">
        {dataset.tables.length} table{dataset.tables.length === 1 ? "" : "s"}:{" "}
        {dataset.tables.map((t, i) => (
          <span key={t.name} title={t.description}>
            {i > 0 ? ", " : ""}
            <span className="mono">{t.name}</span>
          </span>
        ))}
      </p>
      {open ? (
        <form className="stack" onSubmit={submit} noValidate>
          <div className="form-grid">
            <Field
              id={`${id}-schema`}
              label="Schema"
              help={
                <>
                  Loaded into <span className="mono">{primary ?? "the primary store"}</span>.{" "}
                  {`Default: ${dataset.default_schema}`}
                </>
              }
            >
              <input
                id={`${id}-schema`}
                className="input mono"
                placeholder={dataset.default_schema}
                value={schema}
                onChange={(e) => setSchema(e.target.value)}
              />
            </Field>
          </div>
          {fields.length > 0 ? (
            <SchemaFields
              idPrefix={`${id}-opt`}
              fields={fields}
              draft={draft}
              errors={{ ...server.byField, ...(submitted ? errors : {}) }}
              onChange={(name, value) => {
                load.reset();
                setDraft((d) => ({ ...d, [name]: value }));
              }}
            />
          ) : null}
          {load.error && (server.rest || Object.keys(server.byField).length === 0) ? (
            <div className="notice notice-error" role="alert">
              <div className="notice-title">
                <Icon name="alert" /> The dataset did not load
              </div>
              <pre className="notice-message">{server.rest || errorMessage(load.error)}</pre>
            </div>
          ) : null}
          {load.isPending ? (
            <p className="muted small" role="status">
              <span className="spinner spinner-xs" /> Generating and loading the tables…
            </p>
          ) : null}
          {result ? (
            <div className="notice notice-ok" role="status">
              <div className="notice-title">
                <Icon name="check" /> Loaded into{" "}
                <span className="mono">
                  {result.store}.{result.schema}
                </span>
                <span className="muted small">{formatMs(result.elapsed_ms)}</span>
              </div>
              <ul className="result-tables">
                {Object.entries(result.tables).map(([table, rows]) => (
                  <li key={table}>
                    <Link to={path(`/catalog/${encodeURIComponent(result.schema)}/${encodeURIComponent(table)}`)} className="mono">
                      {result.schema}.{table}
                    </Link>{" "}
                    <span className="muted small">{formatNumber(rows)} rows</span>
                  </li>
                ))}
              </ul>
              <div className="notice-actions">
                <Link
                  className="btn btn-sm"
                  to={path("/sql")}
                  state={{
                    sql: `select * from ${quoteIdent(result.schema)}.${quoteIdent(Object.keys(result.tables)[0] ?? "")} limit 100`,
                  }}
                >
                  <Icon name="sql" size={12} /> Query it
                </Link>
              </div>
            </div>
          ) : null}
          <div className="form-actions">
            <button type="submit" className="btn btn-primary" disabled={load.isPending}>
              {load.isPending ? <span className="spinner spinner-xs" /> : <Icon name="download" size={12} />} Load dataset
            </button>
          </div>
        </form>
      ) : null}
    </section>
  );
}

/** Sample datasets that can be loaded into the project's primary store. */
export function SampleDataPage() {
  const services = useServices();
  const stores = useStores();
  const primary = stores.data?.find((s) => s.primary)?.name;
  return (
    <div className="page">
      <PageHeader
        title="Sample data"
        subtitle="Generated datasets to try the platform: they are written as tables into the primary store."
      />
      <QueryState query={services} feature="Services">
        {(catalog) =>
          catalog.datasets.length === 0 ? (
            <EmptyState title="No sample datasets installed">
              Datasets come from plugins. Install one and restart the server to see it here.
            </EmptyState>
          ) : (
            <div className="stack">
              {catalog.datasets.map((d) => (
                <DatasetCard key={d.key} dataset={d} primary={primary} />
              ))}
            </div>
          )
        }
      </QueryState>
    </div>
  );
}
