import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, NavLink, useNavigate, useParams, useSearchParams } from "react-router";

import { useSchemas, useSnapshots, useTableDetail, useTables } from "../api/hooks/catalog";
import { runSql } from "../api/hooks/sql";
import { useStores } from "../api/hooks/stores";
import { projectKey, useProjectId, useProjectPath } from "../api/project";
import type { SchemaInfo, Store } from "../api/types";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { ResultsGrid } from "../components/ResultsGrid";
import { EmptyState, QueryState, Skeleton } from "../components/States";
import { formatDateTime, formatNumber, quoteIdent } from "../lib/format";

/**
 * How a table of `store` is written in SQL: the primary store is the default catalog,
 * every other store is addressed as `store.schema.table`.
 */
export function qualifiedName(store: Store | undefined, schema: string, table: string): string {
  const base = `${quoteIdent(schema)}.${quoteIdent(table)}`;
  return store && !store.primary ? `${quoteIdent(store.name)}.${base}` : base;
}

function SchemaNode({
  schema,
  store,
  search,
  defaultOpen,
}: {
  schema: SchemaInfo;
  store: string | undefined;
  search: string;
  defaultOpen: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const tables = useTables(schema.name, open, store);
  const path = useProjectPath();
  return (
    <li>
      <button type="button" className="tree-row" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <Icon name={open ? "chevronDown" : "chevronRight"} size={14} />
        <Icon name="schema" size={14} className="muted" />
        <span className="tree-label">{schema.name}</span>
        <span className="tree-count">{schema.table_count}</span>
      </button>
      {open ? (
        <ul className="tree-children">
          {tables.isLoading ? (
            <li className="tree-row muted">
              <Skeleton height={12} width="60%" />
            </li>
          ) : null}
          {tables.data?.length === 0 ? <li className="tree-empty muted small">empty</li> : null}
          {tables.data?.map((t) => (
            <li key={t.name}>
              <NavLink
                to={`${path(`/catalog/${encodeURIComponent(t.schema)}/${encodeURIComponent(t.name)}`)}${search}`}
                className="tree-row tree-leaf"
              >
                <Icon name={t.kind === "view" ? "view" : "table"} size={14} className="muted" />
                <span className="tree-label">{t.name}</span>
              </NavLink>
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

type Tab = "columns" | "preview" | "snapshots";

function Preview({ qualified, cacheKey }: { qualified: string; cacheKey: string }) {
  const project = useProjectId();
  const sql = `select * from ${qualified} limit 100`;
  const preview = useQuery({
    queryKey: projectKey(project, "preview", cacheKey),
    queryFn: ({ signal }) => runSql(project, { sql, max_rows: 100 }, signal),
  });
  return (
    <QueryState query={preview}>
      {(res) => <ResultsGrid columns={res.columns} rows={res.rows} pageSize={null} maxHeight={480} />}
    </QueryState>
  );
}

function Snapshots({
  schema,
  table,
  store,
  qualified,
}: {
  schema: string;
  table: string;
  store: string | undefined;
  qualified: string;
}) {
  const navigate = useNavigate();
  const path = useProjectPath();
  const snapshots = useSnapshots(`${schema}.${table}`, store);
  return (
    <QueryState query={snapshots}>
      {(items) =>
        items.length === 0 ? (
          <p className="muted">No snapshots touch this table.</p>
        ) : (
          <div className="grid-scroll">
            <table className="data-grid">
              <thead>
                <tr>
                  <th className="num">Version</th>
                  <th>Time</th>
                  <th>Changes</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {items.map((s) => (
                  // `version` is the exact string for AT (VERSION => ...): snapshot ids of
                  // some stores do not fit a JavaScript number
                  <tr key={s.version}>
                    <td className="num mono">{s.version}</td>
                    <td>{formatDateTime(s.snapshot_time)}</td>
                    <td className="small wrap">
                      {Object.entries(s.changes)
                        .map(([k, v]) => `${k.replace(/_/g, " ")}: ${v.join(", ")}`)
                        .join("; ")}
                    </td>
                    <td className="right">
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() =>
                          navigate(path("/sql"), {
                            state: {
                              sql: `select * from ${qualified} at (version => ${s.version}) limit 100`,
                              run: true,
                            },
                          })
                        }
                      >
                        Query this version
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      }
    </QueryState>
  );
}

function TableDetailView({
  schema,
  table,
  store,
  storeName,
  search,
}: {
  schema: string;
  table: string;
  store: Store | undefined;
  /** The store parameter of the API (undefined = the primary store). */
  storeName: string | undefined;
  search: string;
}) {
  const [tab, setTab] = useState<Tab>("columns");
  const detail = useTableDetail(schema, table, storeName);
  const navigate = useNavigate();
  const path = useProjectPath();
  // unknown capabilities (stores still loading): do not offer what may not exist
  const hasSnapshots = store?.capabilities.snapshots === true;
  const tabs: Tab[] = hasSnapshots ? ["columns", "preview", "snapshots"] : ["columns", "preview"];
  const shown: Tab = tabs.includes(tab) ? tab : "columns";
  return (
    <QueryState query={detail}>
      {(t) => {
        const qualified = qualifiedName(store, t.schema, t.name);
        return (
          <div className="stack">
            <PageHeader
              breadcrumb={
                <>
                  <Link to={`${path("/catalog")}${search}`}>Catalog</Link> / {store ? `${store.name} / ` : ""}
                  {t.schema}
                </>
              }
              title={
                <span className="mono">
                  {t.schema}.{t.name}
                </span>
              }
              subtitle={
                <>
                  <span className="chip chip-sm">{t.kind}</span>{" "}
                  {t.row_count !== null ? `${formatNumber(t.row_count)} rows · ` : ""}
                  {t.columns.length} columns
                  {t.comment ? ` · ${t.comment}` : ""}
                </>
              }
              actions={
                <button
                  type="button"
                  className="btn"
                  onClick={() => navigate(path("/sql"), { state: { sql: `select * from ${qualified} limit 100` } })}
                >
                  <Icon name="sql" /> Open in SQL editor
                </button>
              }
            />
            <div className="tabs" role="tablist">
              {tabs.map((name) => (
                <button
                  key={name}
                  type="button"
                  role="tab"
                  aria-selected={shown === name}
                  className={`tab${shown === name ? " active" : ""}`}
                  onClick={() => setTab(name)}
                >
                  {name[0]?.toUpperCase()}
                  {name.slice(1)}
                </button>
              ))}
            </div>
            <div className="panel">
              {shown === "columns" ? (
                <div className="grid-scroll">
                  <table className="data-grid">
                    <thead>
                      <tr>
                        <th className="num">#</th>
                        <th>Column</th>
                        <th>Type</th>
                        <th>Nullable</th>
                        <th>Comment</th>
                      </tr>
                    </thead>
                    <tbody>
                      {t.columns.map((c) => (
                        <tr key={c.name}>
                          <td className="num muted">{c.position}</td>
                          <td className="mono">{c.name}</td>
                          <td className="mono muted">{c.type}</td>
                          <td>{c.nullable ? "yes" : "no"}</td>
                          <td className="muted">{c.comment ?? ""}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : shown === "preview" ? (
                <Preview qualified={qualified} cacheKey={`${storeName ?? ""}/${t.schema}/${t.name}`} />
              ) : (
                <Snapshots schema={t.schema} table={t.name} store={storeName} qualified={qualified} />
              )}
            </div>
            {!hasSnapshots && store ? (
              <p className="muted small">
                {store.title} stores keep no snapshots: there is no version history or time travel for this
                table.
              </p>
            ) : null}
          </div>
        );
      }}
    </QueryState>
  );
}

export function CatalogPage() {
  const { schema, table } = useParams();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const path = useProjectPath();
  const stores = useStores();
  const requested = params.get("store") ?? undefined;
  const list = stores.data ?? [];
  const store = list.find((s) => s.name === requested) ?? list.find((s) => s.primary) ?? list[0];
  // the primary store is the server's default: no parameter needed
  const storeParam = store && !store.primary ? store.name : requested && !stores.data ? requested : undefined;
  const search = storeParam ? `?store=${encodeURIComponent(storeParam)}` : "";
  const schemas = useSchemas(storeParam, store?.status !== "error");

  return (
    <div className="page page-split">
      <aside className="split-side panel">
        <div className="split-side-head">
          <strong>Store</strong>
        </div>
        {list.length > 1 ? (
          <select
            className="input input-sm catalog-store"
            aria-label="Store"
            value={store?.name ?? ""}
            onChange={(e) => {
              const next = list.find((s) => s.name === e.target.value);
              navigate(`${path("/catalog")}${next && !next.primary ? `?store=${encodeURIComponent(next.name)}` : ""}`);
            }}
          >
            {list.map((s) => (
              <option key={s.name} value={s.name}>
                {s.name} · {s.title}
                {s.primary ? " (primary)" : ""}
              </option>
            ))}
          </select>
        ) : store ? (
          <div className="catalog-store-one">
            <span className="mono strong">{store.name}</span> <span className="chip chip-sm">{store.title}</span>
          </div>
        ) : null}
        {store?.status === "error" ? (
          <p className="test-fail small">This store is not attached: {store.error}</p>
        ) : (
          <QueryState query={schemas}>
            {(items) =>
              items.length === 0 ? (
                <p className="muted small tree-empty">No schemas yet.</p>
              ) : (
                <ul className="tree">
                  {items.map((s) => (
                    <SchemaNode
                      key={`${store?.name ?? ""}/${s.name}`}
                      schema={s}
                      store={storeParam}
                      search={search}
                      defaultOpen={
                        s.name === schema || (!schema && s.table_count > 0 && s.name !== "platybus_meta")
                      }
                    />
                  ))}
                </ul>
              )
            }
          </QueryState>
        )}
      </aside>
      <section className="split-main">
        {schema && table ? (
          <TableDetailView
            key={`${store?.name ?? ""}/${schema}.${table}`}
            schema={schema}
            table={table}
            store={store}
            storeName={storeParam}
            search={search}
          />
        ) : (
          <>
            <PageHeader
              title="Catalog"
              subtitle={
                store ? (
                  <>
                    Schemas and tables of the <span className="mono">{store.name}</span> store
                    {store.primary ? " (primary)" : ""}.
                  </>
                ) : (
                  "Schemas and tables of the project's stores"
                )
              }
            />
            <EmptyState title="Select a table">
              Pick a table on the left to see its columns and a data preview
              {store?.capabilities.snapshots ? ", and its snapshots" : ""}. No tables yet? Load{" "}
              <Link to={path("/data")}>sample data</Link> or run an <Link to={path("/ingestion")}>ingestion job</Link>.
            </EmptyState>
          </>
        )}
      </section>
    </div>
  );
}
