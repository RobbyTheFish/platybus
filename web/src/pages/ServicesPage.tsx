import type { ReactNode } from "react";

import { useServices } from "../api/hooks/hub";
import { CapabilityBadges } from "../components/Capabilities";
import { PageHeader } from "../components/Layout";
import { QueryState } from "../components/States";
import { categoryTitle } from "../stores/model";

function Section({ title, hint, count, children }: { title: string; hint: string; count: number; children: ReactNode }) {
  return (
    <section className="stack-sm">
      <h2 className="section-title">
        {title} <span className="muted">· {count}</span>
      </h2>
      <p className="muted small">{hint}</p>
      {count === 0 ? <p className="muted small">None installed.</p> : <div className="card-grid">{children}</div>}
    </section>
  );
}

/** Hub → Services: the read-only catalog of everything installed that a project can use. */
export function ServicesPage() {
  const services = useServices();
  return (
    <div className="page">
      <PageHeader
        title="Services"
        subtitle="What this hub can run, from its installed plugins. Projects pick from this catalog."
      />
      <QueryState query={services} feature="Services">
        {(c) => (
          <div className="stack-lg">
            <Section title="Stores" hint="Where tables live: lakehouse formats and warehouses." count={c.stores.length}>
              {c.stores.map((s) => (
                <div key={s.key} className="card">
                  <div className="card-title">
                    <span>{s.title}</span>
                    <span className="chip chip-sm">{s.key}</span>
                    <span className="chip chip-sm">{categoryTitle(s.category)}</span>
                  </div>
                  <p className="card-desc">{s.description}</p>
                  <CapabilityBadges capabilities={s.capabilities} />
                  <p className="muted small">
                    {s.zero_config ? "Works without settings. " : ""}
                    {s.sandbox ? `Sandbox: ${s.sandbox.services.join(", ")}. ` : ""}
                    Engines: {s.transforms ? s.transforms.join(", ") || "none" : "any"}
                  </p>
                </div>
              ))}
            </Section>
            <Section title="Transform engines" hint="Build models from SQL files." count={c.transforms.length}>
              {c.transforms.map((t) => (
                <div key={t.name} className="card">
                  <div className="card-title">
                    <span>{t.title}</span> <span className="chip chip-sm">{t.name}</span>
                  </div>
                  <p className="card-desc">{t.description}</p>
                </div>
              ))}
            </Section>
            <Section title="Connectors" hint="Sources that ingestion jobs load from." count={c.connectors.length}>
              {c.connectors.map((k) => (
                <div key={k.key} className="card">
                  <div className="card-title">
                    <span>{k.title}</span> <span className="chip chip-sm">{k.schemes[0] ?? k.key}</span>
                  </div>
                  <p className="card-desc">{k.description}</p>
                  <p className="muted small">
                    {k.schemes.join(", ")}:// · {k.plugin} plugin · {k.strategy === "attach" ? "queryable in SQL" : "load-only"}
                    {k.sandbox ? ` · sandbox: ${k.sandbox.services.join(", ")}` : ""}
                  </p>
                </div>
              ))}
            </Section>
            <Section title="Dashboards" hint="Dashboard providers: native YAML dashboards or web views." count={c.dashboards.length}>
              {c.dashboards.map((d) => (
                <div key={d.name} className="card">
                  <div className="card-title">
                    <span>{d.title}</span> <span className="chip chip-sm">{d.name}</span>
                  </div>
                  <p className="card-desc">{d.description}</p>
                  {d.configurable ? <p className="muted small">Needs settings (the tool&apos;s URL).</p> : null}
                </div>
              ))}
            </Section>
            <Section title="Sample datasets" hint="Generated data to try the platform." count={c.datasets.length}>
              {c.datasets.map((d) => (
                <div key={d.key} className="card">
                  <div className="card-title">
                    <span>{d.title}</span> <span className="chip chip-sm">{d.size}</span>
                  </div>
                  <p className="card-desc">{d.description}</p>
                  <p className="muted small mono">{d.tables.map((t) => t.name).join(", ")}</p>
                </div>
              ))}
            </Section>
            <Section title="Project templates" hint="What a new project starts with." count={c.templates.length}>
              {c.templates.map((t) => (
                <div key={t.key} className="card">
                  <div className="card-title">
                    <span>{t.title}</span> <span className="chip chip-sm">{t.key}</span>
                  </div>
                  <p className="card-desc">{t.description}</p>
                </div>
              ))}
            </Section>
          </div>
        )}
      </QueryState>
    </div>
  );
}
