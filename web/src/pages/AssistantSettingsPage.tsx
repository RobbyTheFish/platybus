import { useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router";

import type { AssistantConfig, AssistantProvider, McpInfo } from "../api/assistant";
import { isApiError } from "../api/client";
import {
  useAssistantConfig,
  useAssistantProviders,
  useMcpInfo,
  useSaveAssistantConfig,
  useTestAssistant,
} from "../api/hooks/assistant";
import { useProjectPath } from "../api/project";
import { Field } from "../components/Field";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, MissingFeature, QueryState } from "../components/States";
import { assistantSettings, clearSecrets } from "../assistant/settings";
import { useCopy } from "../lib/clipboard";
import { safeHttpUrl } from "../lib/url";
import { SchemaFields } from "../plugins/SchemaForm";
import {
  initialDraft,
  parseServerErrors,
  schemaFields,
  validateDraft,
  type Draft,
  type SchemaField,
} from "../plugins/schema";

const EMPTY_SCHEMA = { type: "object", properties: {} };

function fieldsOf(provider: AssistantProvider | undefined): SchemaField[] {
  return schemaFields(provider?.settings_schema ?? EMPTY_SCHEMA);
}

function positiveInt(text: string, label: string): string | null {
  const n = Number(text);
  if (text.trim() === "" || !Number.isInteger(n) || n < 1) return `${label} must be a whole number of at least 1.`;
  return null;
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const { copied, copy } = useCopy();
  return (
    <button type="button" className="btn btn-sm" aria-label={label} title={label} onClick={() => copy(text)}>
      <Icon name={copied ? "check" : "copy"} size={12} /> {copied ? "Copied" : "Copy"}
    </button>
  );
}

function ConfigForm({ config, providers }: { config: AssistantConfig; providers: AssistantProvider[] }) {
  const save = useSaveAssistantConfig();
  const test = useTestAssistant();
  const [provider, setProvider] = useState<string | null>(config.provider ?? providers[0]?.key ?? null);
  const current = providers.find((p) => p.key === provider);
  const fields = useMemo(() => fieldsOf(current), [current]);
  // stored settings belong to the configured provider only
  const stored = provider === config.provider ? config.settings : {};
  const [draft, setDraft] = useState<Draft>(() => initialDraft(fields, stored));
  const [model, setModel] = useState(config.model ?? current?.default_model ?? "");
  const [enabled, setEnabled] = useState(config.enabled);
  const [allowWrites, setAllowWrites] = useState(config.allow_dashboard_writes);
  const [maxSteps, setMaxSteps] = useState(String(config.max_steps));
  const [rowLimit, setRowLimit] = useState(String(config.row_limit));
  const [marketplaceUrl, setMarketplaceUrl] = useState(config.marketplace_url ?? "");
  const [submitted, setSubmitted] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [saved, setSaved] = useState(false);

  const touch = () => {
    setDirty(true);
    setSaved(false);
    test.reset();
  };

  const pick = (next: AssistantProvider) => {
    if (next.key === provider) return;
    touch();
    setProvider(next.key);
    const nextStored = next.key === config.provider ? config.settings : {};
    setDraft(initialDraft(fieldsOf(next), nextStored));
    setModel(next.key === config.provider && config.model ? config.model : (next.default_model ?? ""));
  };

  const settingErrors = validateDraft(fields, draft, stored);
  const marketplaceError =
    marketplaceUrl.trim() && !safeHttpUrl(marketplaceUrl.trim()) ? "Must be an http(s) URL." : null;
  const errors: Record<string, string> = {
    ...settingErrors,
    ...(positiveInt(maxSteps, "Max steps") ? { max_steps: positiveInt(maxSteps, "Max steps") as string } : {}),
    ...(positiveInt(rowLimit, "Row limit") ? { row_limit: positiveInt(rowLimit, "Row limit") as string } : {}),
    ...(marketplaceError ? { marketplace_url: marketplaceError } : {}),
    ...(provider ? {} : { provider: "Pick a provider." }),
  };
  const serverError = save.error && !dirty ? (isApiError(save.error) ? save.error.message : String(save.error)) : null;
  const server = serverError ? parseServerErrors(serverError, fields) : { byField: {}, rest: "" };
  const shown: Record<string, string> = { ...server.byField, ...(submitted ? errors : {}) };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (Object.keys(errors).length > 0) return;
    setDirty(false);
    save.mutate(
      {
        enabled,
        provider,
        model: model.trim() || null,
        settings: assistantSettings(fields, draft, stored),
        allow_dashboard_writes: allowWrites,
        max_steps: Number(maxSteps),
        row_limit: Number(rowLimit),
        skills_enabled: config.skills_enabled,
        marketplace_url: marketplaceUrl.trim() || null,
      },
      {
        onSuccess: () => {
          setSaved(true);
          // typed secrets are stored now: the inputs go back to "stored — leave empty to keep"
          setDraft((d) => clearSecrets(fields, d));
        },
      },
    );
  };

  const testResult = test.data;
  return (
    <form className="stack-lg" onSubmit={submit} noValidate aria-label="Assistant settings">
      {config.problems.length > 0 ? (
        <div className="notice notice-warn" role="status" aria-label="Problems">
          <div className="notice-title">
            <Icon name="alert" /> {config.configured ? "Problems" : "The assistant is not ready"}
          </div>
          <ul className="problems">
            {config.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <section className="panel stack" aria-label="Provider">
        <h2 className="section-title">Provider</h2>
        {providers.length === 0 ? (
          <EmptyState title="No LLM provider is installed">
            Providers come from plugins of kind <code>assistant</code>. Install one and restart the server.
          </EmptyState>
        ) : (
          <div className="pick-grid" role="radiogroup" aria-label="Provider">
            {providers.map((p) => (
              <button
                key={p.key}
                type="button"
                role="radio"
                aria-checked={p.key === provider}
                className={`pick-card${p.key === provider ? " selected" : ""}`}
                onClick={() => pick(p)}
              >
                <span className="pick-title">
                  {p.title} <span className="chip chip-sm">{p.key}</span>
                </span>
                <span className="pick-desc">{p.description}</span>
                <span className="pick-desc muted">
                  {p.requires_key ? "API key required" : "No API key needed"} · plugin {p.plugin}
                </span>
              </button>
            ))}
          </div>
        )}
        {shown.provider ? <p className="field-error">{shown.provider}</p> : null}
        {current ? (
          <div className="form-grid">
            <Field
              id="assistant-model"
              label="Model"
              help={current.default_model ? `Default: ${current.default_model}. Any model id the provider accepts.` : "Any model id the provider accepts."}
            >
              <input
                id="assistant-model"
                className="input mono"
                list="assistant-models"
                autoComplete="off"
                spellCheck={false}
                aria-describedby="assistant-model-help"
                value={model}
                placeholder={current.default_model ?? undefined}
                onChange={(e) => {
                  touch();
                  setModel(e.target.value);
                }}
              />
              <datalist id="assistant-models">
                {current.models.map((m) => (
                  <option key={m} value={m} />
                ))}
              </datalist>
            </Field>
          </div>
        ) : null}
        {current && fields.length > 0 ? (
          <SchemaFields
            key={current.key}
            idPrefix={`assistant-${current.key}`}
            fields={fields}
            draft={draft}
            settings={stored}
            errors={shown}
            onChange={(name, value) => {
              touch();
              setDraft((d) => ({ ...d, [name]: value }));
            }}
          />
        ) : null}
        {server.rest ? (
          <div className="notice notice-error" role="alert">
            <div className="notice-title">
              <Icon name="alert" /> Settings were not saved
            </div>
            <pre className="notice-message">{server.rest}</pre>
          </div>
        ) : null}
      </section>

      <section className="panel stack" aria-label="Behaviour">
        <h2 className="section-title">Behaviour</h2>
        <div className="form-grid">
          <Field id="assistant-enabled" label="Enable the assistant in this project" inline>
            <input
              id="assistant-enabled"
              type="checkbox"
              checked={enabled}
              onChange={(e) => {
                touch();
                setEnabled(e.target.checked);
              }}
            />
          </Field>
          <Field
            id="assistant-writes"
            label="Allow creating and updating dashboards"
            help="Off: the assistant only reads. On: it may write dashboards/*.yml."
            inline
          >
            <input
              id="assistant-writes"
              type="checkbox"
              aria-describedby="assistant-writes-help"
              checked={allowWrites}
              onChange={(e) => {
                touch();
                setAllowWrites(e.target.checked);
              }}
            />
          </Field>
          <Field id="assistant-steps" label="Max steps" help="Tool calls per reply." error={shown.max_steps}>
            <input
              id="assistant-steps"
              className="input"
              type="number"
              min={1}
              aria-describedby="assistant-steps-help"
              value={maxSteps}
              onChange={(e) => {
                touch();
                setMaxSteps(e.target.value);
              }}
            />
          </Field>
          <Field id="assistant-rows" label="Row limit" help="Rows a SQL tool call returns." error={shown.row_limit}>
            <input
              id="assistant-rows"
              className="input"
              type="number"
              min={1}
              aria-describedby="assistant-rows-help"
              value={rowLimit}
              onChange={(e) => {
                touch();
                setRowLimit(e.target.value);
              }}
            />
          </Field>
          <div className="form-wide">
            <Field
              id="assistant-marketplace"
              label="Marketplace URL"
              help="Optional remote skills index (JSON). Bundled skills are always listed."
              error={shown.marketplace_url}
            >
              <input
                id="assistant-marketplace"
                className="input mono"
                type="url"
                autoComplete="off"
                spellCheck={false}
                aria-describedby="assistant-marketplace-help"
                placeholder="https://example.com/skills/index.json"
                value={marketplaceUrl}
                onChange={(e) => {
                  touch();
                  setMarketplaceUrl(e.target.value);
                }}
              />
            </Field>
          </div>
        </div>
      </section>

      {save.error && !serverError ? <ErrorState error={save.error} title="Not saved" compact /> : null}
      {test.error ? <ErrorState error={test.error} title="Test failed" compact /> : null}
      {testResult ? (
        <div className={`notice ${testResult.ok ? "notice-ok" : "notice-error"}`} role="status" aria-label="Connection test">
          <div className="notice-title">
            <Icon name={testResult.ok ? "check" : "alert"} />
            {testResult.ok ? "Connection works" : "Connection failed"}
            {testResult.model ? <span className="chip chip-sm mono">{testResult.model}</span> : null}
          </div>
          {testResult.message ? <pre className="notice-message">{testResult.message}</pre> : null}
        </div>
      ) : null}
      <div className="form-actions">
        <button type="submit" className="btn btn-primary" disabled={save.isPending}>
          {save.isPending ? <span className="spinner spinner-xs" /> : null}
          Save
        </button>
        <button
          type="button"
          className="btn"
          disabled={dirty || test.isPending || !config.provider}
          title={dirty ? "Save the changes first" : undefined}
          onClick={() => test.mutate()}
        >
          {test.isPending ? <span className="spinner spinner-xs" /> : <Icon name="bolt" size={12} />}
          Test connection
        </button>
        {saved && !dirty ? (
          <span className="test-ok" role="status">
            <Icon name="check" size={12} /> Saved
          </span>
        ) : null}
        {dirty ? <span className="muted small">Unsaved changes</span> : null}
      </div>
    </form>
  );
}

function McpSection() {
  const mcp = useMcpInfo();
  const [client, setClient] = useState<keyof McpInfo["client_snippets"]>("claude_desktop");
  if (isApiError(mcp.error) && mcp.error.isMissingEndpoint) return null;
  return (
    <section className="panel stack" aria-label="MCP server">
      <h2 className="section-title">MCP server</h2>
      <p className="small">
        The same tools, for MCP clients such as Claude Desktop or Cursor. Calls use this server&apos;s access rules.
      </p>
      <QueryState query={mcp}>
        {(info) => {
          const stdio = [info.stdio.command, ...info.stdio.args].join(" ");
          const snippet = info.client_snippets[client];
          return (
            <div className="stack">
              <div className="mcp-row">
                <span className="field-label">HTTP</span>
                <code className="mcp-value">{info.http_url}</code>
                <CopyButton text={info.http_url} label="Copy HTTP URL" />
              </div>
              <div className="mcp-row">
                <span className="field-label">stdio</span>
                <code className="mcp-value">{stdio}</code>
                <CopyButton text={stdio} label="Copy stdio command" />
              </div>
              <div className="stack-sm">
                <span className="field-label">Tools</span>
                <ul className="mcp-tools">
                  {info.tools.map((t) => (
                    <li key={t.name}>
                      <span className="mono strong">{t.name}</span>
                      <span className={`chip chip-sm${t.read_only ? " chip-good" : " chip-warn"}`}>
                        {t.read_only ? "read-only" : "writes"}
                      </span>
                      <span className="muted small">{t.description}</span>
                    </li>
                  ))}
                </ul>
              </div>
              <div className="stack-sm">
                <div className="tabs" role="tablist" aria-label="Client config">
                  {(
                    [
                      ["claude_desktop", "Claude Desktop"],
                      ["cursor", "Cursor"],
                    ] as const
                  ).map(([key, label]) => (
                    <button
                      key={key}
                      type="button"
                      role="tab"
                      aria-selected={client === key}
                      className={`tab${client === key ? " active" : ""}`}
                      onClick={() => setClient(key)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <pre className="code-block" aria-label={`${client === "cursor" ? "Cursor" : "Claude Desktop"} config`}>
                  {snippet}
                </pre>
                <div>
                  <CopyButton text={snippet} label="Copy client config" />
                </div>
              </div>
            </div>
          );
        }}
      </QueryState>
    </section>
  );
}

/** `/p/:project/settings/assistant`: provider, model, limits, connection test, MCP. */
export function AssistantSettingsPage() {
  const path = useProjectPath();
  const config = useAssistantConfig();
  const providers = useAssistantProviders();
  const missing = [config.error, providers.error].some((e) => isApiError(e) && e.isMissingEndpoint);
  return (
    <div className="page page-narrow">
      <PageHeader
        breadcrumb={<Link to={path("/settings")}>Settings</Link>}
        title="Assistant"
        subtitle="The LLM provider of this project's assistant. API keys are stored in .env and never shown again."
        actions={
          <Link className="btn btn-sm" to={path("/assistant")}>
            <Icon name="sparkle" size={12} /> Open assistant
          </Link>
        }
      />
      {missing ? (
        <MissingFeature feature="Assistant features" />
      ) : (
        <div className="stack-lg">
          {providers.error ? <ErrorState error={providers.error} title="Could not load the providers" /> : null}
          <QueryState query={config}>
            {(c) => (providers.data ? <ConfigForm config={c} providers={providers.data} /> : null)}
          </QueryState>
          <McpSection />
        </div>
      )}
    </div>
  );
}
