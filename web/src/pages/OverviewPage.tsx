import type { ReactNode } from "react";
import { Link } from "react-router";

import { useConnections } from "../api/hooks/connections";
import { useProject } from "../api/hooks/hub";
import { useModels, usePipelines, useRuns } from "../api/hooks/pipelines";
import { useProjectId, useProjectPath } from "../api/project";
import { CapabilityBadges } from "../components/Capabilities";
import { Icon, type IconName } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { QueryState, Skeleton } from "../components/States";
import { isIngestionJob } from "../ingestion/spec";
import { Labels } from "./HomePage";
import { LastRun, RunsTable } from "./PipelinesPage";

function Card({
  title,
  icon,
  to,
  action,
  children,
}: {
  title: string;
  icon: IconName;
  to: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="panel overview-card">
      <header className="overview-head">
        <Link to={to} className="overview-title">
          <Icon name={icon} size={14} /> {title}
        </Link>
        {action}
      </header>
      <div className="overview-body">{children}</div>
    </section>
  );
}

function Next({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link to={to} className="next-step">
      <Icon name="plus" size={12} /> {children}
    </Link>
  );
}

/** Project home: what each plane holds and the obvious next step when it is empty. */
export function OverviewPage() {
  const id = useProjectId();
  const path = useProjectPath();
  const project = useProject(id);
  const connections = useConnections();
  const pipelines = usePipelines();
  const models = useModels();
  const runs = useRuns({ limit: 8 });
  const jobs = (pipelines.data ?? []).filter(isIngestionJob);
  const transformPipelines = (pipelines.data ?? []).filter((p) => p.steps.models > 0);
  const p = project.data;

  return (
    <div className="page">
      <PageHeader
        title={p?.title ?? id}
        subtitle={
          <>
            <span className="mono">{id}</span>
            {p?.description ? ` · ${p.description}` : ""} {p ? <Labels labels={p.labels} /> : null}
          </>
        }
        actions={
          <>
            <Link className="btn" to={path("/sql")}>
              <Icon name="sql" /> Query
            </Link>
            <Link className="btn btn-primary" to={path("/ingestion/new")}>
              <Icon name="ingest" /> New ingestion job
            </Link>
          </>
        }
      />
      <div className="overview-grid">
        <Card title="Stores" icon="catalog" to={path("/stores")}>
          {p ? (
            p.stores.length === 0 ? (
              <Next to={path("/stores")}>Add a store</Next>
            ) : (
              <ul className="overview-list">
                {p.stores.map((s) => (
                  <li key={s.name}>
                    <div>
                      <Link to={`${path("/catalog")}${s.primary ? "" : `?store=${encodeURIComponent(s.name)}`}`} className="mono strong">
                        {s.name}
                      </Link>{" "}
                      <span className="chip chip-sm">{s.title}</span>
                      {s.primary ? <span className="chip chip-sm chip-good">primary</span> : null}
                      {s.status === "error" ? (
                        <span className="chip chip-sm chip-bad" title={s.error ?? undefined}>
                          error
                        </span>
                      ) : null}
                    </div>
                    <CapabilityBadges capabilities={s.capabilities} showMissing={false} />
                  </li>
                ))}
              </ul>
            )
          ) : (
            <Skeleton height={40} />
          )}
        </Card>

        <Card title="Sources" icon="connections" to={path("/sources")}>
          <QueryState query={connections} feature="Connections" skeleton={<Skeleton height={40} />}>
            {(list) =>
              list.length === 0 ? (
                <>
                  <p className="muted small">Nothing to load from yet.</p>
                  <Next to={path("/sources")}>Add a source</Next>
                </>
              ) : (
                <ul className="overview-list">
                  {list.map((c) => (
                    <li key={c.name}>
                      <span className="mono strong">{c.name}</span> <span className="chip chip-sm">{c.scheme}</span>
                    </li>
                  ))}
                </ul>
              )
            }
          </QueryState>
        </Card>

        <Card title="Ingestion jobs" icon="ingest" to={path("/ingestion")}>
          {pipelines.data === undefined ? (
            <Skeleton height={40} />
          ) : jobs.length === 0 ? (
            <>
              <p className="muted small">
                {connections.data?.length ? "Load a source into the store." : "Add a source first, then load it."}
              </p>
              <Next to={path(connections.data?.length ? "/ingestion/new" : "/sources")}>
                {connections.data?.length ? "New ingestion job" : "Add a source"}
              </Next>
            </>
          ) : (
            <ul className="overview-list">
              {jobs.map((j) => (
                <li key={j.name} className="overview-row">
                  <Link to={path(`/pipelines/${encodeURIComponent(j.name)}`)} className="mono">
                    {j.name}
                  </Link>
                  <LastRun run={j.last_run} />
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card
          title="Models"
          icon="model"
          to={path("/models")}
          action={p?.transform ? <span className="chip chip-sm">engine: {p.transform}</span> : null}
        >
          <QueryState query={models} feature="Models" skeleton={<Skeleton height={40} />}>
            {(list) =>
              list.length === 0 ? (
                <>
                  <p className="muted small">No models: SQL files in models/ build tables from the raw data.</p>
                  <Next to={`${path("/files")}?new=models/`}>Write a model</Next>
                </>
              ) : (
                <>
                  <p className="small">
                    <strong>{list.length}</strong> model{list.length === 1 ? "" : "s"} in{" "}
                    {new Set(list.map((m) => m.schema)).size} schema(s)
                    {transformPipelines.length ? `, built by ${transformPipelines.map((t) => t.name).join(", ")}` : ""}
                  </p>
                  <ul className="overview-list">
                    {list.slice(0, 6).map((m) => (
                      <li key={`${m.schema}.${m.name}`}>
                        <Link
                          to={path(`/models/${encodeURIComponent(m.schema)}/${encodeURIComponent(m.name)}`)}
                          className="mono"
                        >
                          {m.schema}.{m.name}
                        </Link>{" "}
                        <span className="chip chip-sm">{m.materialized}</span>
                      </li>
                    ))}
                  </ul>
                </>
              )
            }
          </QueryState>
        </Card>
      </div>

      <section className="stack">
        <h2 className="section-title">
          Recent runs · <Link to={path("/runs")}>all runs</Link>
        </h2>
        <div className="panel">
          <QueryState query={runs} feature="Runs">
            {(list) => <RunsTable runs={list} />}
          </QueryState>
        </div>
      </section>

      <section className="stack">
        <h2 className="section-title">Quick actions</h2>
        <div className="row-actions wrap-actions">
          <Link className="btn btn-sm" to={path("/sources")}>
            <Icon name="connections" size={12} /> Add a source
          </Link>
          <Link className="btn btn-sm" to={path("/data")}>
            <Icon name="box" size={12} /> Load sample data
          </Link>
          <Link className="btn btn-sm" to={path("/catalog")}>
            <Icon name="table" size={12} /> Browse tables
          </Link>
          <Link className="btn btn-sm" to={path("/files")}>
            <Icon name="file" size={12} /> Edit files
          </Link>
          <Link className="btn btn-sm" to={path("/dashboards")}>
            <Icon name="dashboard" size={12} /> Dashboards
          </Link>
        </div>
      </section>
    </div>
  );
}
