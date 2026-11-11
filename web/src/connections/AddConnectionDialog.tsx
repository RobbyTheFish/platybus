import { useMemo, useState, type FormEvent } from "react";

import { isApiError } from "../api/client";
import { useConnectors, useCreateConnection, useDeleteConnection } from "../api/hooks/connections";
import type { ConnectionCreate, ConnectionCreated, Connector, ConnectorValues } from "../api/types";
import { Dialog } from "../components/Dialog";
import { Field } from "../components/Field";
import { Icon } from "../components/Icon";
import { EmptyState, ErrorState, QueryState } from "../components/States";
import { errorMessage } from "../lib/errors";
import { SandboxToggle } from "../sandbox/SandboxPreset";
import { fieldAria } from "../lib/forms";
import { CheckResult } from "./CheckResult";
import { ConnectorForm } from "./ConnectorForm";
import { initialValues, NAME_MAX_LENGTH, toPayloadValues, validateConnectionName, validateValues } from "./form";

/** What the form is for: a connector's generated form or a hand-written URL. */
type Source = { kind: "connector"; connector: Connector } | { kind: "url" };

function matches(connector: Connector, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return [connector.key, connector.title, connector.description, connector.plugin, ...connector.schemes].some(
    (text) => text.toLowerCase().includes(q),
  );
}

function ConnectorPicker({ onPick }: { onPick: (source: Source) => void }) {
  const connectors = useConnectors();
  const [query, setQuery] = useState("");
  return (
    <QueryState query={connectors} feature="Connectors">
      {(items) => {
        if (items.length === 0) {
          return (
            <EmptyState title="No connector plugins installed">
              Connectors are delivered as plugins. Install the standard set with{" "}
              <code>pip install &apos;platybus[standard]&apos;</code> and restart the server. You can still
              add a connection from a raw URL once a plugin handles its scheme.
            </EmptyState>
          );
        }
        const visible = items.filter((c) => matches(c, query));
        const groups = new Map<string, Connector[]>();
        for (const connector of visible) {
          const key = connector.plugin || "other";
          groups.set(key, [...(groups.get(key) ?? []), connector]);
        }
        return (
          <div className="stack">
            <div className="input-group">
              <input
                className="input"
                type="search"
                aria-label="Search connectors"
                placeholder="Search connectors…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                autoFocus
              />
            </div>
            {visible.length === 0 ? <p className="muted">No connector matches “{query}”.</p> : null}
            {[...groups.entries()].map(([plugin, list]) => (
              <section key={plugin}>
                <h3 className="group-title">
                  <Icon name="plugin" size={12} /> {plugin} plugin
                </h3>
                <div className="pick-grid">
                  {list.map((connector) => (
                    <button
                      type="button"
                      key={connector.key}
                      className="pick-card"
                      onClick={() => onPick({ kind: "connector", connector })}
                    >
                      <span className="pick-title">
                        {connector.title}
                        <span className="chip chip-sm">{connector.schemes[0] ?? connector.key}</span>
                      </span>
                      <span className="pick-desc">{connector.description}</span>
                    </button>
                  ))}
                </div>
              </section>
            ))}
            <button type="button" className="btn btn-ghost btn-sm link-row" onClick={() => onPick({ kind: "url" })}>
              <Icon name="sql" /> Advanced: enter a raw URL instead
            </button>
          </div>
        );
      }}
    </QueryState>
  );
}

interface Draft {
  name: string;
  description: string;
  test: boolean;
  url: string;
  values: ConnectorValues;
  /** Use the connector's sandbox preset instead of the form values. */
  sandbox: boolean;
}

function buildRequest(source: Source, draft: Draft, replace: boolean): ConnectionCreate {
  const base = {
    name: draft.name,
    description: draft.description.trim() || null,
    replace,
    test: draft.test,
  };
  return source.kind === "url"
    ? { ...base, url: draft.url.trim() }
    : {
        ...base,
        connector: source.connector.key,
        values:
          draft.sandbox && source.connector.sandbox
            ? (source.connector.sandbox.settings as ConnectorValues)
            : toPayloadValues(source.connector, draft.values),
      };
}

function Result({
  result,
  onEdit,
  onDone,
  onQuery,
  onBrowse,
  onDeleted,
}: {
  result: ConnectionCreated;
  onEdit: () => void;
  onDone: () => void;
  onQuery: (name: string) => void;
  onBrowse: (name: string) => void;
  onDeleted: () => void;
}) {
  const remove = useDeleteConnection();
  const { connection, check } = result;
  const failed = check !== null && check !== undefined && !check.ok;
  return (
    <div className="stack">
      <div className="notice notice-ok" role="status">
        <div className="notice-title">
          <Icon name="check" />
          Source <span className="mono">{connection.name}</span> {result.replaced ? "replaced" : "saved"}
        </div>
        <div className="mono small url-wrap">{connection.url}</div>
      </div>
      {(result.warnings ?? []).map((warning) => (
        <div className="notice notice-warn" key={warning} role="status">
          <div className="notice-title">
            <Icon name="alert" /> Warning
          </div>
          <pre className="notice-message">{warning}</pre>
        </div>
      ))}
      {check ? <CheckResult check={check} /> : <p className="muted small">The connection was not tested.</p>}
      {failed ? (
        <p className="small muted">
          The connection is saved anyway. Fix its settings and replace it, keep it as it is (for example when
          the source is temporarily offline), or delete it.
        </p>
      ) : null}
      {remove.error ? <ErrorState error={remove.error} title="Could not delete" compact /> : null}
      <div className="dialog-actions">
        {failed ? (
          <>
            <button
              type="button"
              className="btn btn-ghost"
              disabled={remove.isPending}
              onClick={() => remove.mutate(connection.name, { onSuccess: onDeleted })}
            >
              <Icon name="trash" /> Delete
            </button>
            <button type="button" className="btn" onClick={onDone}>
              Keep as is
            </button>
            <button type="button" className="btn btn-primary" onClick={onEdit}>
              Edit and replace
            </button>
          </>
        ) : (
          <>
            <button type="button" className="btn" onClick={() => onBrowse(connection.name)}>
              <Icon name="folder" /> Browse
            </button>
            {connection.strategy === "attach" ? (
              <button type="button" className="btn" onClick={() => onQuery(connection.name)}>
                <Icon name="sql" /> Query in SQL editor
              </button>
            ) : null}
            <button type="button" className="btn btn-primary" onClick={onDone}>
              Done
            </button>
          </>
        )}
      </div>
    </div>
  );
}

/**
 * "Add connection" wizard: pick a connector, fill in the generated form (or a raw
 * URL), then see the saved connection with warnings and the reachability check.
 */
export function AddConnectionDialog({
  open,
  onClose,
  onCreated,
  onQuery,
  onBrowse,
}: {
  open: boolean;
  onClose: () => void;
  onCreated?: (result: ConnectionCreated) => void;
  onQuery: (name: string) => void;
  onBrowse: (name: string) => void;
}) {
  return (
    <Dialog open={open} onClose={onClose} title="Add source" size="lg">
      <Wizard onClose={onClose} onCreated={onCreated} onQuery={onQuery} onBrowse={onBrowse} />
    </Dialog>
  );
}

function Wizard({
  onClose,
  onCreated,
  onQuery,
  onBrowse,
}: {
  onClose: () => void;
  onCreated?: (result: ConnectionCreated) => void;
  onQuery: (name: string) => void;
  onBrowse: (name: string) => void;
}) {
  const create = useCreateConnection();
  const [source, setSource] = useState<Source | null>(null);
  const [draft, setDraft] = useState<Draft>({
    name: "",
    description: "",
    test: true,
    url: "",
    values: {},
    sandbox: false,
  });
  const [submitted, setSubmitted] = useState(false);
  const [result, setResult] = useState<ConnectionCreated | null>(null);
  /** The saved connection is being edited: the next submit replaces it. */
  const [replacing, setReplacing] = useState(false);

  const nameError = validateConnectionName(draft.name);
  const fieldErrors = useMemo(
    () =>
      source?.kind === "connector" && !(draft.sandbox && source.connector.sandbox)
        ? validateValues(source.connector, draft.values)
        : {},
    [source, draft.values, draft.sandbox],
  );
  const urlError =
    source?.kind === "url"
      ? !draft.url.trim()
        ? "Enter a URL."
        : /^[a-z][a-z0-9+.-]*:\/\//i.test(draft.url.trim())
          ? null
          : "A URL starts with a scheme, e.g. postgres://… or https://…"
      : null;
  const valid = !nameError && !urlError && Object.keys(fieldErrors).length === 0;
  const conflict = isApiError(create.error) && create.error.status === 409;

  const pick = (next: Source) => {
    setSource(next);
    setSubmitted(false);
    create.reset();
    setDraft((d) => ({
      ...d,
      sandbox: false,
      values: next.kind === "connector" ? initialValues(next.connector) : {},
    }));
  };

  const submit = (replace: boolean) => {
    setSubmitted(true);
    if (!source || !valid) return;
    create.mutate(buildRequest(source, draft, replace), {
      onSuccess: (created) => {
        setResult(created);
        onCreated?.(created);
      },
    });
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    submit(replacing);
  };

  if (result) {
    return (
      <Result
        result={result}
        onDone={onClose}
        onDeleted={onClose}
        onQuery={onQuery}
        onBrowse={onBrowse}
        onEdit={() => {
          setResult(null);
          setReplacing(true);
          setSubmitted(false);
          create.reset();
          // secrets are sent once and never kept on screen: they are typed again
          if (source?.kind === "connector") {
            const secrets = source.connector.fields.filter((f) => f.secret || f.kind === "password");
            setDraft((d) => ({
              ...d,
              values: { ...d.values, ...Object.fromEntries(secrets.map((f) => [f.name, ""])) },
            }));
          }
        }}
      />
    );
  }

  if (!source) return <ConnectorPicker onPick={pick} />;

  const nameId = "conn-name";
  const descId = "conn-description";
  const urlId = "conn-url";
  const shownNameError = submitted || draft.name ? nameError : null;
  return (
    <form className="stack" onSubmit={onSubmit} noValidate>
      <div className="wizard-head">
        {replacing ? null : (
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setSource(null)}>
            <Icon name="chevronLeft" /> Connectors
          </button>
        )}
        <span className="strong">{source.kind === "url" ? "Raw URL" : source.connector.title}</span>
        {source.kind === "connector" ? <span className="chip chip-sm">{source.connector.plugin} plugin</span> : null}
      </div>

      {replacing ? (
        <p className="muted small">
          Editing <span className="mono">{draft.name}</span>: saving replaces the stored connection.
          {source.kind === "connector" && source.connector.fields.some((f) => f.secret)
            ? " Secret fields were cleared — enter them again."
            : ""}
        </p>
      ) : null}

      <div className="form-grid">
        <Field
          id={nameId}
          label="Source name"
          required
          error={shownNameError}
          help={
            <>
              The SQL alias of the connection: query it as <code>{draft.name || "name"}.schema.table</code>.
              Lowercase letters, digits and underscores.
            </>
          }
        >
          <input
            {...fieldAria(nameId, { help: true, error: shownNameError, required: true })}
            className="input mono"
            type="text"
            autoComplete="off"
            spellCheck={false}
            maxLength={NAME_MAX_LENGTH + 1}
            placeholder="warehouse"
            value={draft.name}
            readOnly={replacing}
            onChange={(e) => {
              create.reset();
              setDraft((d) => ({ ...d, name: e.target.value }));
            }}
            autoFocus
          />
        </Field>
        <Field id={descId} label="Description">
          <input
            id={descId}
            className="input"
            type="text"
            autoComplete="off"
            value={draft.description}
            onChange={(e) => setDraft((d) => ({ ...d, description: e.target.value }))}
          />
        </Field>
      </div>

      {source.kind === "url" ? (
        <Field
          id={urlId}
          label="URL"
          required
          error={submitted ? urlError : null}
          help={
            <>
              Never paste a password here: the URL is written to <code>connections.yml</code> as is. Reference
              secrets as <code>{"${ENV_VAR}"}</code> and define them in the project&apos;s <code>.env</code>.
            </>
          }
        >
          <input
            {...fieldAria(urlId, { help: true, error: submitted ? urlError : null, required: true })}
            className="input mono"
            type="text"
            autoComplete="off"
            spellCheck={false}
            placeholder="postgres://user:${PG_PASSWORD}@host:5432/db"
            value={draft.url}
            onChange={(e) => setDraft((d) => ({ ...d, url: e.target.value }))}
          />
        </Field>
      ) : (
        <>
          {source.connector.sandbox ? (
            <SandboxToggle
              id="conn-sandbox"
              preset={source.connector.sandbox}
              checked={draft.sandbox}
              onChange={(sandbox) => setDraft((d) => ({ ...d, sandbox }))}
            />
          ) : null}
          {draft.sandbox && source.connector.sandbox ? null : (
            <ConnectorForm
              connector={source.connector}
              values={draft.values}
              errors={submitted ? fieldErrors : {}}
              onChange={(name, value) => setDraft((d) => ({ ...d, values: { ...d.values, [name]: value } }))}
            />
          )}
        </>
      )}

      <label className="check-row">
        <input
          type="checkbox"
          checked={draft.test}
          onChange={(e) => setDraft((d) => ({ ...d, test: e.target.checked }))}
        />
        Test the connection after saving
      </label>

      {conflict ? (
        <div className="notice notice-warn" role="alert">
          <div className="notice-title">
            <Icon name="alert" /> A connection named <span className="mono">{draft.name}</span> already exists
          </div>
          <p className="notice-text">Replace it with these settings, or change the name above.</p>
          <div>
            <button type="button" className="btn btn-sm" disabled={create.isPending} onClick={() => submit(true)}>
              Replace existing connection
            </button>
          </div>
        </div>
      ) : create.error ? (
        <div className="notice notice-error" role="alert">
          <div className="notice-title">
            <Icon name="alert" /> Could not save the connection
          </div>
          <pre className="notice-message">{errorMessage(create.error)}</pre>
        </div>
      ) : null}

      <div className="dialog-actions">
        <button type="button" className="btn" onClick={onClose}>
          Cancel
        </button>
        <button type="submit" className="btn btn-primary" disabled={create.isPending}>
          {create.isPending ? <span className="spinner spinner-xs" /> : null}
          {replacing ? "Replace connection" : draft.test ? "Save and test" : "Save"}
        </button>
      </div>
    </form>
  );
}
