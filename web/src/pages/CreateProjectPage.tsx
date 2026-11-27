import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { useCreateProject, useServices } from "../api/hooks/hub";
import { projectPath } from "../api/project";
import type { Connector, Dataset, JsonSchema, ProjectCreated, ServiceCatalog, StoreType } from "../api/types";
import { CapabilityBadges } from "../components/Capabilities";
import { Field } from "../components/Field";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { QueryState } from "../components/States";
import { ConnectorForm } from "../connections/ConnectorForm";
import { initialValues, validateConnectionName, validateValues } from "../connections/form";
import { errorMessage } from "../lib/errors";
import { formatMs, formatNumber } from "../lib/format";
import { fieldAria } from "../lib/forms";
import { SchemaFields } from "../plugins/SchemaForm";
import { initialDraft, schemaFields, validateDraft, type SchemaField } from "../plugins/schema";
import { SandboxToggle } from "../sandbox/SandboxPreset";
import { StoreSettingsForm, StoreTypeCards } from "../stores/StoreSettings";
import { categoryTitle, newStoreDraft, storeServerErrors, validateStore } from "../stores/model";
import {
  buildCreateRequest,
  clearDraft,
  compatibleTransforms,
  EMPTY_STATE,
  errorStep,
  labelErrors,
  loadDraft,
  pickTransform,
  saveDraft,
  STEP_TITLES,
  STEPS,
  suggestId,
  validateProjectId,
  type SourceDraft,
  type Step,
  type WizardState,
} from "../wizard/model";

type Patch = (patch: Partial<WizardState>) => void;

function datasetFields(dataset: Dataset | undefined): SchemaField[] {
  return dataset?.options_schema ? schemaFields(dataset.options_schema as JsonSchema) : [];
}

/** Every problem of a step, keyed by field (empty = the step is complete). */
function stepErrors(step: Step, state: WizardState, catalog: ServiceCatalog): Record<string, string> {
  const errors: Record<string, string> = {};
  if (step === "basics") {
    const idError = validateProjectId(state.id);
    if (idError) errors.id = idError;
    if (state.title.length > 120) errors.title = "At most 120 characters.";
    for (const [i, message] of Object.entries(labelErrors(state.labels))) errors[`label.${i}`] = message;
  } else if (step === "store") {
    if (!state.store) errors.type = "Pick a store type.";
    else Object.assign(errors, validateStore(catalog.stores.find((t) => t.key === state.store?.type), state.store));
  } else if (step === "transform") {
    const type = catalog.stores.find((t) => t.key === state.store?.type);
    const ok = compatibleTransforms(type, catalog.transforms);
    if (ok.length > 0 && !ok.some((t) => t.name === state.transform)) errors.transform = "Pick a transform engine.";
  } else if (step === "ingestion") {
    const names = new Set<string>();
    for (const source of state.sources) {
      const nameError = validateConnectionName(source.name);
      if (nameError) errors[`source.${source.uid}.name`] = nameError;
      else if (names.has(source.name)) errors[`source.${source.uid}.name`] = "Two sources have this name.";
      names.add(source.name);
      const connector = catalog.connectors.find((c) => c.key === source.connector);
      if (connector && !(source.sandbox && connector.sandbox)) {
        for (const [field, message] of Object.entries(validateValues(connector, source.values))) {
          errors[`source.${source.uid}.${field}`] = message;
        }
      }
    }
    if (state.dataset) {
      const dataset = catalog.datasets.find((d) => d.key === state.dataset?.name);
      for (const [field, message] of Object.entries(validateDraft(datasetFields(dataset), state.dataset.options, {}))) {
        errors[`dataset.${field}`] = message;
      }
    }
  }
  return errors;
}

/** Errors of one source / the dataset, with the prefix stripped (for its form). */
function scoped(errors: Record<string, string>, prefix: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, message] of Object.entries(errors)) {
    if (key.startsWith(prefix)) out[key.slice(prefix.length)] = message;
  }
  return out;
}

function ServerError({ error }: { error: unknown }) {
  return (
    <div className="notice notice-error" role="alert">
      <div className="notice-title">
        <Icon name="alert" /> The project was not created
      </div>
      <pre className="notice-message">{errorMessage(error)}</pre>
    </div>
  );
}

// --------------------------------------------------------------------------- steps

function BasicsStep({
  state,
  patch,
  errors,
  catalog,
}: {
  state: WizardState;
  patch: Patch;
  errors: Record<string, string>;
  catalog: ServiceCatalog;
}) {
  return (
    <div className="stack">
      <div className="form-grid">
        <Field id="np-title" label="Project name" error={errors.title} help="Display name; can be changed later.">
          <input
            {...fieldAria("np-title", { help: true, error: errors.title })}
            className="input"
            type="text"
            autoComplete="off"
            placeholder="My shop analytics"
            value={state.title}
            onChange={(e) =>
              patch({ title: e.target.value, ...(state.idEdited ? {} : { id: suggestId(e.target.value) }) })
            }
            autoFocus
          />
        </Field>
        <Field
          id="np-id"
          label="Project id"
          required
          error={errors.id}
          help="Permanent: the directory name and part of every address. 3–63 lowercase letters, digits, hyphens."
        >
          <input
            {...fieldAria("np-id", { help: true, error: errors.id, required: true })}
            className="input mono"
            type="text"
            autoComplete="off"
            spellCheck={false}
            placeholder="my-shop"
            value={state.id}
            onChange={(e) => patch({ id: e.target.value, idEdited: true })}
          />
        </Field>
        <div className="form-wide">
          <Field id="np-description" label="Description">
            <textarea
              id="np-description"
              className="input textarea"
              rows={2}
              value={state.description}
              onChange={(e) => patch({ description: e.target.value })}
            />
          </Field>
        </div>
      </div>
      <fieldset className="check-list">
        <legend className="field-label">Labels</legend>
        <p className="field-help">Key/value pairs to find and group projects, e.g. env: dev.</p>
        {state.labels.map((row, i) => (
          <div className="list-row" key={i}>
            <input
              className="input input-sm mono"
              aria-label={`Label ${i + 1} key`}
              placeholder="key"
              value={row.key}
              onChange={(e) =>
                patch({ labels: state.labels.map((r, j) => (j === i ? { ...r, key: e.target.value } : r)) })
              }
            />
            <input
              className="input input-sm mono"
              aria-label={`Label ${i + 1} value`}
              placeholder="value"
              value={row.value}
              onChange={(e) =>
                patch({ labels: state.labels.map((r, j) => (j === i ? { ...r, value: e.target.value } : r)) })
              }
            />
            <button
              type="button"
              className="btn btn-sm btn-ghost btn-icon"
              aria-label={`Remove label ${i + 1}`}
              onClick={() => patch({ labels: state.labels.filter((_, j) => j !== i) })}
            >
              <Icon name="close" size={12} />
            </button>
            {errors[`label.${i}`] ? (
              <span className="field-error" role="alert">
                {errors[`label.${i}`]}
              </span>
            ) : null}
          </div>
        ))}
        <div>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => patch({ labels: [...state.labels, { key: "", value: "" }] })}
          >
            <Icon name="plus" size={12} /> Add label
          </button>
        </div>
      </fieldset>
      <div className="stack-sm">
        <span className="field-label">Start from</span>
        <div className="pick-grid" role="radiogroup" aria-label="Template">
          {catalog.templates.map((t) => (
            <button
              type="button"
              key={t.key}
              role="radio"
              aria-checked={state.template === t.key}
              className={`pick-card${state.template === t.key ? " selected" : ""}`}
              onClick={() => patch({ template: t.key })}
            >
              <span className="pick-title">{t.title}</span>
              <span className="pick-desc">{t.description}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

function StoreStep({
  state,
  patch,
  errors,
  catalog,
}: {
  state: WizardState;
  patch: Patch;
  errors: Record<string, string>;
  catalog: ServiceCatalog;
}) {
  const type = catalog.stores.find((t) => t.key === state.store?.type);
  const select = (next: StoreType) => {
    if (next.key === state.store?.type) return;
    patch({
      store: newStoreDraft(next, state.store?.name || "lake"),
      transform: pickTransform(state.transform, next, catalog.transforms),
    });
  };
  if (catalog.stores.length === 0) {
    return <p className="test-fail">No store types are installed on this server.</p>;
  }
  return (
    <div className="stack">
      <p className="muted">
        Where the project&apos;s tables live. More stores can be added later; the first one is the primary store.
      </p>
      <StoreTypeCards types={catalog.stores} selected={state.store?.type ?? null} onSelect={select} />
      {errors.type ? (
        <p className="field-error" role="alert">
          {errors.type}
        </p>
      ) : null}
      {type && state.store ? (
        <section className="panel stack">
          <h3 className="section-title">
            {type.title} settings <span className="chip chip-sm">{categoryTitle(type.category)}</span>
          </h3>
          <StoreSettingsForm
            idPrefix="np-store"
            type={type}
            value={state.store}
            errors={errors}
            onChange={(store) => patch({ store })}
          />
        </section>
      ) : null}
    </div>
  );
}

function TransformStep({
  state,
  patch,
  errors,
  catalog,
}: {
  state: WizardState;
  patch: Patch;
  errors: Record<string, string>;
  catalog: ServiceCatalog;
}) {
  const type = catalog.stores.find((t) => t.key === state.store?.type);
  const ok = new Set(compatibleTransforms(type, catalog.transforms).map((t) => t.name));
  if (catalog.transforms.length === 0) {
    return (
      <p className="muted">
        No transform engine is installed: the project can load and query data, but not build models.
      </p>
    );
  }
  return (
    <div className="stack">
      <p className="muted">The engine that builds the project&apos;s models (SQL files in models/).</p>
      <div className="pick-grid" role="radiogroup" aria-label="Transform engine">
        {catalog.transforms.map((t) => {
          const disabled = !ok.has(t.name);
          return (
            <button
              type="button"
              key={t.name}
              role="radio"
              aria-checked={state.transform === t.name}
              aria-disabled={disabled}
              disabled={disabled}
              className={`pick-card${state.transform === t.name ? " selected" : ""}`}
              onClick={() => patch({ transform: t.name })}
            >
              <span className="pick-title">
                {t.title} <span className="chip chip-sm">{t.name}</span>
              </span>
              <span className="pick-desc">{t.description}</span>
              {disabled && type ? (
                <span className="pick-reason">
                  <Icon name="alert" size={11} /> Not supported by {type.title} stores (supported:{" "}
                  {(type.transforms ?? []).join(", ") || "none"})
                </span>
              ) : null}
            </button>
          );
        })}
      </div>
      {errors.transform ? (
        <p className="field-error" role="alert">
          {errors.transform}
        </p>
      ) : null}
    </div>
  );
}

let nextUid = 1;

function ConnectorCards({ connectors, onPick }: { connectors: Connector[]; onPick: (c: Connector) => void }) {
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const visible = connectors.filter(
    (c) => !q || [c.key, c.title, c.description, ...c.schemes].some((t) => t.toLowerCase().includes(q)),
  );
  return (
    <div className="stack-sm">
      <input
        className="input"
        type="search"
        aria-label="Search connectors"
        placeholder="Search connectors…"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        autoFocus
      />
      <div className="pick-grid">
        {visible.map((c) => (
          <button type="button" key={c.key} className="pick-card" onClick={() => onPick(c)}>
            <span className="pick-title">
              {c.title} <span className="chip chip-sm">{c.schemes[0] ?? c.key}</span>
            </span>
            <span className="pick-desc">{c.description}</span>
          </button>
        ))}
      </div>
      {visible.length === 0 ? <p className="muted small">No connector matches “{query}”.</p> : null}
    </div>
  );
}

function SourceEditor({
  source,
  connector,
  errors,
  onChange,
  onRemove,
}: {
  source: SourceDraft;
  connector: Connector | undefined;
  errors: Record<string, string>;
  onChange: (next: SourceDraft) => void;
  onRemove: () => void;
}) {
  const id = `np-src-${source.uid}`;
  return (
    <section className="panel stack" aria-label={`Source ${source.name || connector?.title || ""}`}>
      <div className="wizard-head">
        <span className="strong">{connector?.title ?? source.connector}</span>
        {connector ? <span className="chip chip-sm">{connector.plugin} plugin</span> : null}
        <span className="toolbar-spacer" />
        <button type="button" className="btn btn-sm btn-ghost" onClick={onRemove}>
          <Icon name="trash" size={12} /> Remove
        </button>
      </div>
      <div className="form-grid">
        <Field
          id={`${id}-name`}
          label="Source name"
          required
          error={errors.name}
          help={
            <>
              Its SQL alias: <code>{source.name || "name"}.schema.table</code>.
            </>
          }
        >
          <input
            {...fieldAria(`${id}-name`, { help: true, error: errors.name, required: true })}
            className="input mono"
            autoComplete="off"
            spellCheck={false}
            value={source.name}
            onChange={(e) => onChange({ ...source, name: e.target.value })}
          />
        </Field>
        <Field id={`${id}-description`} label="Description">
          <input
            id={`${id}-description`}
            className="input"
            autoComplete="off"
            value={source.description}
            onChange={(e) => onChange({ ...source, description: e.target.value })}
          />
        </Field>
      </div>
      {connector?.sandbox ? (
        <SandboxToggle
          id={`${id}-sandbox`}
          preset={connector.sandbox}
          checked={source.sandbox}
          onChange={(sandbox) => onChange({ ...source, sandbox })}
        />
      ) : null}
      {connector && !(source.sandbox && connector.sandbox) ? (
        <ConnectorForm
          connector={connector}
          values={source.values}
          errors={errors}
          onChange={(name, value) => onChange({ ...source, values: { ...source.values, [name]: value } })}
        />
      ) : null}
    </section>
  );
}

function IngestionStep({
  state,
  patch,
  errors,
  catalog,
}: {
  state: WizardState;
  patch: Patch;
  errors: Record<string, string>;
  catalog: ServiceCatalog;
}) {
  const [picking, setPicking] = useState(false);
  const dataset = catalog.datasets.find((d) => d.key === state.dataset?.name);
  const fields = datasetFields(dataset);
  const add = (connector: Connector) => {
    const taken = new Set(state.sources.map((s) => s.name));
    let name = connector.key.replace(/[^a-z0-9_]/g, "_");
    if (!/^[a-z_]/.test(name)) name = `src_${name}`;
    for (let i = 2; taken.has(name); i += 1) name = `${connector.key}_${i}`;
    patch({
      sources: [
        ...state.sources,
        { uid: nextUid++, name, connector: connector.key, description: "", values: initialValues(connector), sandbox: false },
      ],
    });
    setPicking(false);
  };
  return (
    <div className="stack-lg">
      <section className="stack">
        <h3 className="section-title">Sources (optional)</h3>
        <p className="muted small">
          Systems to load data from. Each source is checked after the project is created; an unreachable one is kept
          and reported. Ingestion jobs that load them are created inside the project.
        </p>
        {state.sources.map((source) => (
          <SourceEditor
            key={source.uid}
            source={source}
            connector={catalog.connectors.find((c) => c.key === source.connector)}
            errors={scoped(errors, `source.${source.uid}.`)}
            onChange={(next) => patch({ sources: state.sources.map((s) => (s.uid === source.uid ? next : s)) })}
            onRemove={() => patch({ sources: state.sources.filter((s) => s.uid !== source.uid) })}
          />
        ))}
        {picking ? (
          <div className="panel stack">
            <div className="wizard-head">
              <span className="strong">Add a source</span>
              <span className="toolbar-spacer" />
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setPicking(false)}>
                Cancel
              </button>
            </div>
            {catalog.connectors.length === 0 ? (
              <p className="muted">No connector plugins are installed.</p>
            ) : (
              <ConnectorCards connectors={catalog.connectors} onPick={add} />
            )}
          </div>
        ) : (
          <div>
            <button type="button" className="btn btn-sm" onClick={() => setPicking(true)}>
              <Icon name="plus" size={12} /> Add source
            </button>
          </div>
        )}
      </section>
      <section className="stack">
        <h3 className="section-title">Sample data (optional)</h3>
        {catalog.datasets.length === 0 ? (
          <p className="muted small">No sample datasets are installed on this server.</p>
        ) : (
          <>
            <Field id="np-dataset" label="Load a sample dataset into the primary store">
              <select
                id="np-dataset"
                className="input"
                value={state.dataset?.name ?? ""}
                onChange={(e) => {
                  const next = catalog.datasets.find((d) => d.key === e.target.value);
                  patch({
                    dataset: next ? { name: next.key, schema: "", options: initialDraft(datasetFields(next), {}) } : null,
                  });
                }}
              >
                <option value="">No sample data</option>
                {catalog.datasets.map((d) => (
                  <option key={d.key} value={d.key}>
                    {d.title} ({d.size})
                  </option>
                ))}
              </select>
            </Field>
            {dataset && state.dataset ? (
              <div className="panel stack">
                <p className="small">{dataset.description}</p>
                <p className="muted small">
                  Tables: <span className="mono">{dataset.tables.map((t) => t.name).join(", ")}</span>
                </p>
                <div className="form-grid">
                  <Field id="np-dataset-schema" label="Schema" help={`Default: ${dataset.default_schema}`}>
                    <input
                      id="np-dataset-schema"
                      className="input mono"
                      placeholder={dataset.default_schema}
                      value={state.dataset.schema}
                      onChange={(e) =>
                        state.dataset && patch({ dataset: { ...state.dataset, schema: e.target.value } })
                      }
                    />
                  </Field>
                </div>
                {fields.length > 0 ? (
                  <SchemaFields
                    idPrefix="np-dataset-opt"
                    fields={fields}
                    draft={state.dataset.options}
                    errors={scoped(errors, "dataset.")}
                    onChange={(name, value) =>
                      state.dataset &&
                      patch({ dataset: { ...state.dataset, options: { ...state.dataset.options, [name]: value } } })
                    }
                  />
                ) : null}
              </div>
            ) : null}
          </>
        )}
      </section>
    </div>
  );
}

function ReviewRow({ label, children, onEdit }: { label: string; children: ReactNode; onEdit: () => void }) {
  return (
    <div className="review-row">
      <dt>{label}</dt>
      <dd>{children}</dd>
      <dd className="right">
        <button type="button" className="btn btn-xs btn-ghost" onClick={onEdit}>
          Edit
        </button>
      </dd>
    </div>
  );
}

function ReviewStep({ state, catalog, go }: { state: WizardState; catalog: ServiceCatalog; go: (s: Step) => void }) {
  const type = catalog.stores.find((t) => t.key === state.store?.type);
  const transform = catalog.transforms.find((t) => t.name === state.transform);
  const template = catalog.templates.find((t) => t.key === state.template);
  const dataset = catalog.datasets.find((d) => d.key === state.dataset?.name);
  const labels = state.labels.filter((l) => l.key.trim());
  return (
    <dl className="review">
      <ReviewRow label="Project" onEdit={() => go("basics")}>
        <span className="strong">{state.title || state.id}</span> <span className="mono muted">{state.id}</span>
        {state.description ? <div className="muted small">{state.description}</div> : null}
        {labels.length ? (
          <div className="small">
            {labels.map((l) => (
              <span key={l.key} className="chip chip-sm">
                {l.key}
                {l.value ? `: ${l.value}` : ""}
              </span>
            ))}
          </div>
        ) : null}
        <div className="muted small">Template: {template?.title ?? state.template}</div>
      </ReviewRow>
      <ReviewRow label="Store" onEdit={() => go("store")}>
        {type && state.store ? (
          <>
            <span className="mono strong">{state.store.name}</span> · {type.title}{" "}
            <span className="chip chip-sm">{categoryTitle(type.category)}</span>
            {state.store.sandbox && type.sandbox ? <span className="chip chip-sm">sandbox</span> : null}
            <div>
              <CapabilityBadges capabilities={type.capabilities} />
            </div>
          </>
        ) : (
          <span className="muted">Server default</span>
        )}
      </ReviewRow>
      <ReviewRow label="Transform" onEdit={() => go("transform")}>
        {transform ? transform.title : <span className="muted">none</span>}
      </ReviewRow>
      <ReviewRow label="Ingestion" onEdit={() => go("ingestion")}>
        {state.sources.length === 0 ? <div className="muted">No sources</div> : null}
        {state.sources.map((s) => (
          <div key={s.uid}>
            <span className="mono">{s.name}</span>{" "}
            <span className="chip chip-sm">{catalog.connectors.find((c) => c.key === s.connector)?.title ?? s.connector}</span>
            {s.sandbox ? <span className="chip chip-sm">sandbox</span> : null}
          </div>
        ))}
        <div className="muted small">Sample data: {dataset ? dataset.title : "none"}</div>
      </ReviewRow>
    </dl>
  );
}

function ResultView({ created }: { created: ProjectCreated }) {
  const project = created.project;
  const at = (sub: string) => projectPath(project.id, sub);
  const failedSources = created.source_checks.filter((c) => !c.ok);
  return (
    <div className="stack-lg">
      <div className="notice notice-ok" role="status">
        <div className="notice-title">
          <Icon name="check" /> Project <span className="mono">{project.id}</span> created
        </div>
        <p className="notice-text">{project.title}</p>
      </div>
      {created.store_check ? (
        <section className="stack-sm">
          <h3 className="section-title">Store</h3>
          <div className={`notice ${created.store_check.ok ? "notice-ok" : "notice-warn"}`} role="status">
            <div className="notice-title">
              <Icon name={created.store_check.ok ? "check" : "alert"} />
              <span className="mono">{created.store_check.name}</span>{" "}
              {created.store_check.ok ? "is attached" : "check failed"}
              <span className="muted small">{formatMs(created.store_check.latency_ms)}</span>
            </div>
            {created.store_check.message ? <pre className="notice-message">{created.store_check.message}</pre> : null}
          </div>
        </section>
      ) : null}
      {created.source_checks.length > 0 ? (
        <section className="stack-sm">
          <h3 className="section-title">Sources</h3>
          {created.source_checks.map((check) => (
            <div key={check.name} className={`notice ${check.ok ? "notice-ok" : "notice-warn"}`} role="status">
              <div className="notice-title">
                <Icon name={check.ok ? "check" : "alert"} />
                <span className="mono">{check.name}</span> {check.ok ? "is reachable" : "is not reachable yet"}
                <span className="muted small">{formatMs(check.latency_ms)}</span>
              </div>
              {check.message ? <pre className="notice-message">{check.message}</pre> : null}
            </div>
          ))}
          {failedSources.length > 0 ? (
            <p className="muted small">
              The sources are saved anyway. Fix them on the <Link to={at("/sources")}>Sources</Link> page.
            </p>
          ) : null}
        </section>
      ) : null}
      {created.dataset || created.dataset_error ? (
        <section className="stack-sm">
          <h3 className="section-title">Sample data</h3>
          {created.dataset ? (
            <div className="notice notice-ok" role="status">
              <div className="notice-title">
                <Icon name="check" /> Loaded {created.dataset.dataset} into{" "}
                <span className="mono">
                  {created.dataset.store}.{created.dataset.schema}
                </span>
                <span className="muted small">{formatMs(created.dataset.elapsed_ms)}</span>
              </div>
              <p className="notice-text small">
                {Object.entries(created.dataset.tables)
                  .map(([t, n]) => `${t}: ${formatNumber(n)} rows`)
                  .join(" · ")}
              </p>
            </div>
          ) : (
            <div className="notice notice-warn" role="status">
              <div className="notice-title">
                <Icon name="alert" /> The sample data did not load
              </div>
              <pre className="notice-message">{created.dataset_error}</pre>
              <p className="notice-text">
                Try again from <Link to={at("/data")}>Sample data</Link>.
              </p>
            </div>
          )}
        </section>
      ) : null}
      {created.warnings.map((w) => (
        <div key={w} className="notice notice-warn" role="status">
          <div className="notice-title">
            <Icon name="alert" /> Warning
          </div>
          <pre className="notice-message">{w}</pre>
        </div>
      ))}
      <section className="stack-sm">
        <h3 className="section-title">Next</h3>
        <div className="row-actions wrap-actions">
          <Link className="btn btn-primary" to={at("")}>
            <Icon name="home" /> Open the project
          </Link>
          <Link className="btn" to={at("/ingestion/new")}>
            <Icon name="ingest" /> New ingestion job
          </Link>
          <Link className="btn" to={at("/sql")}>
            <Icon name="sql" /> SQL editor
          </Link>
          <Link className="btn" to={at("/data")}>
            <Icon name="box" /> Load sample data
          </Link>
        </div>
      </section>
    </div>
  );
}

// --------------------------------------------------------------------------- wizard

function Wizard({ catalog }: { catalog: ServiceCatalog }) {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const create = useCreateProject();
  // a reload keeps what was typed (secrets excepted): the draft lives in sessionStorage
  const [restored] = useState(() => loadDraft(catalog));
  const [state, setState] = useState<WizardState>(() => {
    if (!restored) return EMPTY_STATE;
    nextUid = Math.max(nextUid, ...restored.sources.map((s) => s.uid + 1));
    return restored;
  });
  const [restoredNotice, setRestoredNotice] = useState(restored !== null);
  /** Steps whose errors are shown (visited and left with "Next", or failed on the server). */
  const [shown, setShown] = useState<Set<Step>>(new Set());
  const [serverError, setServerError] = useState<{ step: Step; error: unknown } | null>(null);
  const [created, setCreated] = useState<ProjectCreated | null>(null);
  const topRef = useRef<HTMLDivElement>(null);

  const requested = params.get("step");
  const step: Step = (STEPS as readonly string[]).includes(requested ?? "") ? (requested as Step) : "basics";
  const index = STEPS.indexOf(step);

  // a zero-config store is preselected so the quickest path is Next, Next, Create
  useEffect(() => {
    if (state.store || catalog.stores.length === 0) return;
    const first = catalog.stores.find((t) => t.zero_config) ?? catalog.stores[0];
    if (!first) return;
    setState((s) => ({
      ...s,
      store: newStoreDraft(first, "lake"),
      transform: pickTransform(s.transform, first, catalog.transforms),
    }));
  }, [catalog, state.store]);

  useEffect(() => {
    if (!created) saveDraft(state, catalog);
  }, [state, catalog, created]);

  const startOver = () => {
    clearDraft();
    setState(EMPTY_STATE);
    setShown(new Set());
    setServerError(null);
    setRestoredNotice(false);
    go("basics");
  };

  const patch: Patch = (p) => {
    setState((s) => ({ ...s, ...p }));
    if (serverError) setServerError(null);
  };

  const errorsByStep = useMemo(() => {
    const out = {} as Record<Step, Record<string, string>>;
    for (const s of STEPS) out[s] = stepErrors(s, state, catalog);
    return out;
  }, [state, catalog]);

  const type = catalog.stores.find((t) => t.key === state.store?.type);
  const server = serverError?.step === step ? serverError.error : null;
  const serverFields =
    server && step === "store" ? storeServerErrors(type, errorMessage(server)).byField : ({} as Record<string, string>);
  const errors = shown.has(step) || server ? { ...errorsByStep[step], ...serverFields } : serverFields;

  const go = (next: Step) => {
    setParams({ step: next });
    topRef.current?.scrollIntoView?.({ block: "start" });
  };

  const firstInvalid = STEPS.find((s) => s !== "review" && Object.keys(errorsByStep[s]).length > 0);

  const next = () => {
    setShown((v) => new Set(v).add(step));
    if (Object.keys(errorsByStep[step]).length > 0) return;
    const following = STEPS[index + 1];
    if (following) go(following);
  };

  const submit = () => {
    if (firstInvalid) {
      setShown(new Set(STEPS));
      go(firstInvalid);
      return;
    }
    const ds = catalog.datasets.find((d) => d.key === state.dataset?.name);
    create.mutate(buildCreateRequest(state, catalog, datasetFields(ds)), {
      onSuccess: (result) => {
        clearDraft();
        setCreated(result);
        setParams({ step: "done" }, { replace: true });
      },
      onError: (error) => {
        const at = errorStep(error);
        setServerError({ step: at, error });
        if (at !== step) go(at);
      },
    });
  };

  if (created) {
    return (
      <div className="stack-lg" ref={topRef}>
        <PageHeader breadcrumb={<Link to="/">Projects</Link>} title="Project created" />
        <ResultView created={created} />
      </div>
    );
  }

  return (
    <div className="stack-lg" ref={topRef}>
      <PageHeader
        breadcrumb={<Link to="/">Projects</Link>}
        title="Create project"
        subtitle="A project bundles its store, transform engine, sources and ingestion jobs. Everything is written as code into the project directory."
      />
      <ol className="stepper" aria-label="Steps">
        {STEPS.map((s, i) => {
          const invalid = shown.has(s) && Object.keys(errorsByStep[s]).length > 0;
          const failed = serverError?.step === s;
          return (
            <li key={s} className={`step${s === step ? " active" : ""}${i < index ? " done" : ""}`}>
              <button
                type="button"
                className="step-button"
                aria-current={s === step ? "step" : undefined}
                onClick={() => go(s)}
              >
                <span className="step-num">{invalid || failed ? <Icon name="alert" size={11} /> : i + 1}</span>
                <span>{STEP_TITLES[s]}</span>
              </button>
            </li>
          );
        })}
      </ol>
      <div className="wizard-body">
        {restoredNotice ? (
          <div className="notice" role="status">
            <div className="notice-title">
              <Icon name="history" /> Your draft was restored
              <span className="toolbar-spacer" />
              <button type="button" className="btn btn-xs" onClick={startOver}>
                Start over
              </button>
              <button
                type="button"
                className="btn btn-xs btn-ghost btn-icon"
                aria-label="Dismiss"
                onClick={() => setRestoredNotice(false)}
              >
                <Icon name="close" size={11} />
              </button>
            </div>
            <p className="notice-text small">Passwords and other secrets are never kept: type them again.</p>
          </div>
        ) : null}
        {server ? <ServerError error={server} /> : null}
        {step === "basics" ? <BasicsStep state={state} patch={patch} errors={errors} catalog={catalog} /> : null}
        {step === "store" ? <StoreStep state={state} patch={patch} errors={errors} catalog={catalog} /> : null}
        {step === "transform" ? (
          <TransformStep state={state} patch={patch} errors={errors} catalog={catalog} />
        ) : null}
        {step === "ingestion" ? (
          <IngestionStep state={state} patch={patch} errors={errors} catalog={catalog} />
        ) : null}
        {step === "review" ? (
          <>
            <ReviewStep state={state} catalog={catalog} go={go} />
            {firstInvalid ? (
              <p className="test-fail small" role="alert">
                <Icon name="alert" size={11} /> The {STEP_TITLES[firstInvalid]} step needs attention.
              </p>
            ) : null}
            {create.isPending ? (
              <p className="muted small" role="status">
                Creating the project: writing files, opening the store
                {state.sources.length ? ", checking the sources" : ""}
                {state.dataset ? ", loading the sample data" : ""}…
              </p>
            ) : null}
          </>
        ) : null}
      </div>
      <div className="wizard-actions">
        <button type="button" className="btn" onClick={() => {
            if (index > 0) {
              go(STEPS[index - 1] as Step);
              return;
            }
            clearDraft();
            navigate("/");
          }}>
          {index > 0 ? (
            <>
              <Icon name="chevronLeft" /> Back
            </>
          ) : (
            "Cancel"
          )}
        </button>
        <span className="toolbar-spacer" />
        {step === "review" ? (
          <button type="button" className="btn btn-primary" disabled={create.isPending} onClick={submit}>
            {create.isPending ? <span className="spinner spinner-xs" /> : <Icon name="check" />}
            Create project
          </button>
        ) : (
          <button type="button" className="btn btn-primary" onClick={next}>
            Next <Icon name="chevronRight" />
          </button>
        )}
      </div>
    </div>
  );
}

/** `/new`: the create-project wizard (basics → store → transform → ingestion → review). */
export function CreateProjectPage() {
  const services = useServices();
  return (
    <div className="page page-narrow">
      <QueryState query={services} feature="Services">
        {(catalog) => <Wizard catalog={catalog} />}
      </QueryState>
    </div>
  );
}
