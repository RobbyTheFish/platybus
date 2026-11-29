import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";

import { isApiError } from "../api/client";
import {
  usePlugins,
  usePluginSelection,
  useSavePluginSettings,
  useSetPluginSelection,
} from "../api/hooks/plugins";
import type { JsonSchema, PluginInfo, PluginKind, PluginSelection, PluginSettings } from "../api/types";
import { ConfirmDialog } from "../components/Dialog";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, QueryState } from "../components/States";
import { errorMessage } from "../lib/errors";
import { SchemaForm } from "../plugins/SchemaForm";

const SECTIONS: { kind: PluginKind; title: string; hint: string }[] = [
  {
    kind: "connector",
    title: "Connectors",
    hint: "Every installed connector is available when you add a connection.",
  },
  {
    kind: "transform",
    title: "Transform engines",
    hint: "One engine builds the models of every pipeline.",
  },
  {
    kind: "dashboards",
    title: "Dashboards",
    hint: "Enabled providers appear as tabs in Dashboards, in this order.",
  },
];

function StateBadges({ plugin, enabled }: { plugin: PluginInfo; enabled: boolean }) {
  if (plugin.error) {
    return (
      <span className="badge badge-failed">
        <Icon name="close" size={11} /> failed
      </span>
    );
  }
  return (
    <>
      {plugin.active ? (
        <span className="badge badge-success">
          <Icon name="check" size={11} /> active
        </span>
      ) : enabled && !plugin.configured ? null : (
        <span className="badge">installed</span>
      )}
      {!plugin.configured ? (
        <span className="badge badge-warn">
          <Icon name="alert" size={11} /> not configured
        </span>
      ) : null}
    </>
  );
}

function SettingsPanel({ plugin }: { plugin: PluginInfo }) {
  const save = useSavePluginSettings();
  // Re-mount the form after a save and whenever the stored settings change: it
  // restarts from the stored (masked) values, so a typed secret does not stay on screen.
  const [version, setVersion] = useState(0);
  if (!plugin.settings_schema) return null;
  const invalid = isApiError(save.error) && save.error.status === 400;
  return (
    <div className="plugin-settings">
      {plugin.settings_error && plugin.configured ? (
        <div className="notice notice-warn" role="status">
          <pre className="notice-message">{plugin.settings_error}</pre>
        </div>
      ) : null}
      {plugin.settings_sandbox ? (
        <div className="plugin-sandbox">
          <button
            type="button"
            className="btn btn-sm"
            disabled={save.isPending}
            onClick={() =>
              save.mutate(
                { name: plugin.name, settings: plugin.settings_sandbox?.settings ?? {} },
                { onSuccess: () => setVersion((v) => v + 1) },
              )
            }
          >
            <Icon name="flask" size={12} /> Use sandbox
          </button>
          <span className="muted small">
            Points the plugin at the local {plugin.settings_sandbox.services.join(", ")} of the{" "}
            <Link to="/sandbox">sandbox</Link> (on demand: start it there first).
          </span>
        </div>
      ) : null}
      <SchemaForm
        key={`${version}:${JSON.stringify(plugin.settings ?? {})}`}
        idPrefix={`ps-${plugin.name}`}
        schema={plugin.settings_schema as JsonSchema}
        settings={(plugin.settings ?? {}) as PluginSettings}
        pending={save.isPending}
        serverError={invalid ? errorMessage(save.error) : null}
        saved={save.isSuccess}
        onSubmit={(settings) =>
          save.mutate({ name: plugin.name, settings }, { onSuccess: () => setVersion((v) => v + 1) })
        }
      />
      {save.error && !invalid ? <ErrorState error={save.error} title="Could not save settings" compact /> : null}
    </div>
  );
}

function PluginCard({
  plugin,
  enabled,
  open,
  onToggle,
  control,
}: {
  plugin: PluginInfo;
  /** Selected for this project (even if it still needs settings). */
  enabled: boolean;
  open: boolean;
  onToggle: () => void;
  control?: React.ReactNode;
}) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    if (open && typeof ref.current?.scrollIntoView === "function") {
      ref.current.scrollIntoView({ block: "nearest" });
    }
    // only when the card is opened from a link (first render)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <article ref={ref} className={`plugin${plugin.error ? " plugin-failed" : ""}`} aria-label={plugin.title || plugin.name}>
      <div className="plugin-head">
        {control ? <div className="plugin-control">{control}</div> : null}
        <div className="plugin-main">
          <div className="plugin-title">
            <span className="strong">{plugin.title || plugin.name}</span>
            <span className="mono muted small">{plugin.name}</span>
            <StateBadges plugin={plugin} enabled={enabled} />
          </div>
          {plugin.description ? <p className="plugin-desc">{plugin.description}</p> : null}
          <p className="muted small mono">
            {plugin.package ?? "unknown package"}
            {plugin.version ? ` ${plugin.version}` : ""}
          </p>
          {plugin.error ? <pre className="card-error-text">{plugin.error}</pre> : null}
        </div>
        {plugin.settings_schema ? (
          <button
            type="button"
            className={`btn btn-sm${open ? " active" : ""}`}
            aria-expanded={open}
            aria-label={`Configure ${plugin.title || plugin.name}`}
            onClick={onToggle}
          >
            <Icon name="settings" size={12} /> Configure
          </button>
        ) : null}
      </div>
      {open ? <SettingsPanel plugin={plugin} /> : null}
    </article>
  );
}

function moved(list: string[], name: string, delta: number): string[] {
  const index = list.indexOf(name);
  const target = index + delta;
  if (index < 0 || target < 0 || target >= list.length) return list;
  const next = [...list];
  next.splice(index, 1);
  next.splice(target, 0, name);
  return next;
}

function Sections({ plugins, selection }: { plugins: PluginInfo[]; selection: PluginSelection | undefined }) {
  const [params, setParams] = useSearchParams();
  const select = useSetPluginSelection();
  const [pendingTransform, setPendingTransform] = useState<string | null>(null);
  const [open, setOpen] = useState<Set<string>>(() => new Set(params.get("configure")?.split(",") ?? []));

  const toggle = (name: string) => {
    setOpen((current) => {
      const next = new Set(current);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
    if (params.has("configure")) {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.delete("configure");
          return next;
        },
        { replace: true },
      );
    }
  };

  const installedProviders = plugins.filter((p) => p.kind === "dashboards" && !p.error).map((p) => p.name);
  // null from the server = every installed provider
  const enabledProviders = (selection?.dashboards ?? installedProviders).filter((n) => installedProviders.includes(n));
  const transform = selection?.transform ?? plugins.find((p) => p.kind === "transform" && p.active)?.name ?? null;
  const busy = select.isPending;

  const setProviders = (dashboards: string[]) => select.mutate({ dashboards });

  const control = (plugin: PluginInfo): React.ReactNode => {
    if (plugin.error) return null;
    if (plugin.kind === "transform") {
      return (
        <input
          type="radio"
          name="transform-engine"
          aria-label={`Use ${plugin.title || plugin.name} as the transform engine`}
          checked={transform === plugin.name}
          disabled={busy}
          onChange={() => {
            select.reset();
            setPendingTransform(plugin.name);
          }}
        />
      );
    }
    if (plugin.kind === "dashboards") {
      const index = enabledProviders.indexOf(plugin.name);
      const enabled = index >= 0;
      const last = enabled && enabledProviders.length === 1;
      return (
        <>
          <input
            type="checkbox"
            aria-label={`Enable ${plugin.title || plugin.name}`}
            title={last ? "At least one dashboard provider stays enabled" : undefined}
            checked={enabled}
            disabled={busy || last}
            onChange={(e) =>
              setProviders(
                e.target.checked
                  ? [...enabledProviders, plugin.name]
                  : enabledProviders.filter((n) => n !== plugin.name),
              )
            }
          />
          <span className="reorder">
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-xs"
              aria-label={`Move ${plugin.title || plugin.name} up`}
              disabled={busy || !enabled || index === 0}
              onClick={() => setProviders(moved(enabledProviders, plugin.name, -1))}
            >
              <Icon name="arrowUp" size={12} />
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-xs"
              aria-label={`Move ${plugin.title || plugin.name} down`}
              disabled={busy || !enabled || index === enabledProviders.length - 1}
              onClick={() => setProviders(moved(enabledProviders, plugin.name, 1))}
            >
              <Icon name="arrowDown" size={12} />
            </button>
          </span>
        </>
      );
    }
    return null;
  };

  const order = (list: PluginInfo[], kind: PluginKind): PluginInfo[] => {
    if (kind !== "dashboards") return list;
    const rank = (p: PluginInfo) => {
      const index = enabledProviders.indexOf(p.name);
      return index < 0 ? enabledProviders.length : index;
    };
    return [...list].sort((a, b) => rank(a) - rank(b));
  };

  const failed = plugins.filter((p) => p.kind === null || p.kind === undefined);
  const target = plugins.find((p) => p.name === pendingTransform);

  return (
    <div className="stack-lg">
      {select.error && pendingTransform === null ? (
        <ErrorState error={select.error} title="Could not change the selection" compact />
      ) : null}
      {SECTIONS.map((section) => {
        const list = order(
          plugins.filter((p) => p.kind === section.kind),
          section.kind,
        );
        return (
          <section key={section.kind} aria-label={section.title}>
            <h2 className="section-title">
              {section.title} <span className="muted">· {list.length}</span>
            </h2>
            <p className="section-hint">{section.hint}</p>
            {list.length === 0 ? (
              <p className="muted panel">
                No {section.title.toLowerCase()} plugin is installed. Install the standard set with{" "}
                <code>pip install &apos;platybus[standard]&apos;</code>.
              </p>
            ) : (
              <div className="plugin-list">
                {list.map((plugin) => (
                  <PluginCard
                    key={plugin.name}
                    plugin={plugin}
                    enabled={
                      plugin.kind === "dashboards"
                        ? enabledProviders.includes(plugin.name)
                        : plugin.kind === "transform"
                          ? transform === plugin.name
                          : true
                    }
                    open={open.has(plugin.name)}
                    onToggle={() => toggle(plugin.name)}
                    control={control(plugin)}
                  />
                ))}
              </div>
            )}
          </section>
        );
      })}
      {failed.length > 0 ? (
        <section aria-label="Failed to load">
          <h2 className="section-title">Failed to load</h2>
          <div className="plugin-list">
            {failed.map((plugin) => (
              <PluginCard key={plugin.name} plugin={plugin} enabled={false} open={false} onToggle={() => undefined} />
            ))}
          </div>
        </section>
      ) : null}

      <ConfirmDialog
        open={pendingTransform !== null}
        title="Switch transform engine"
        confirmLabel={`Use ${target?.title || pendingTransform || ""}`}
        pending={select.isPending}
        error={select.error ? <ErrorState error={select.error} title="Could not switch" compact /> : null}
        onClose={() => setPendingTransform(null)}
        onConfirm={() => {
          if (pendingTransform === null) return;
          select.mutate({ transform: pendingTransform }, { onSuccess: () => setPendingTransform(null) });
        }}
      >
        <p>
          Build models with <span className="strong">{target?.title || pendingTransform}</span> instead of{" "}
          <span className="mono">{transform ?? "the current engine"}</span>?
        </p>
        <p className="muted small">
          The choice is saved to the project and applies to the next pipeline runs; runs in progress finish
          with the current engine. Models must be written for the selected engine.
        </p>
      </ConfirmDialog>
    </div>
  );
}

export function PluginsPage() {
  const plugins = usePlugins();
  const selection = usePluginSelection();
  return (
    <div className="page">
      <PageHeader
        title="Plugins"
        subtitle="Connectors, transform engines and dashboard providers are plugins: pick what this project uses."
      />
      <QueryState query={plugins} feature="Plugins">
        {(items) =>
          items.length === 0 ? (
            <EmptyState title="No plugins installed">
              Platybus core ships without connectors, transform engines or dashboards. Install the standard set
              with <code>pip install &apos;platybus[standard]&apos;</code> and restart the server.
            </EmptyState>
          ) : (
            <>
              {selection.error ? (
                <ErrorState error={selection.error} title="Could not load the plugin selection" compact />
              ) : null}
              <Sections plugins={items} selection={selection.data} />
            </>
          )
        }
      </QueryState>
    </div>
  );
}
