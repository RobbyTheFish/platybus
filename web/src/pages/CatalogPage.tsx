import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, NavLink, useNavigate, useParams } from "react-router";

import { useSchemas, useSnapshots, useTableDetail, useTables } from "../api/hooks/catalog";
import { runSql } from "../api/hooks/sql";
import type { SchemaInfo } from "../api/types";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { ResultsGrid } from "../components/ResultsGrid";
import { EmptyState, QueryState, Skeleton } from "../components/States";
import { formatDateTime, formatNumber, quoteIdent } from "../lib/format";

function SchemaNode({ schema, defaultOpen }: { schema: SchemaInfo; defaultOpen: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const tables = useTables(schema.name, open);
  return (
    <li>
      <button
        type="button"
        className="tree-row"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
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
                to={`/catalog/${encodeURIComponent(t.schema)}/${encodeURIComponent(t.name)}`}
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

function Preview({ schema, table }: { schema: string; table: string }) {
  const sql = `select * from ${quoteIdent(schema)}.${quoteIdent(table)} limit 100`;
  const preview = useQuery({
    queryKey: ["preview", schema, table],
    queryFn: ({ signal }) => runSql({ sql, max_rows: 100 }, signal),
  });
  return (
    <QueryState query={preview}>
      {(res) => <ResultsGrid columns={res.columns} rows={res.rows} pageSize={null} maxHeight={480} />}
    </QueryState>
  );
}

function Snapshots({ schema, table }: { schema: string; table: string }) {
  const navigate = useNavigate();
  const snapshots = useSnapshots(`${schema}.${table}`);
  const qualified = `${quoteIdent(schema)}.${quoteIdent(table)}`;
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
                  <tr key={s.snapshot_id}>
                    <td className="num">{s.snapshot_id}</td>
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
                          navigate("/sql", {
                            state: {
                              sql: `select * from ${qualified} at (version => ${s.snapshot_id}) limit 100`,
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

function TableDetailView({ schema, table }: { schema: string; table: string }) {
  const [tab, setTab] = useState<Tab>("columns");
  const detail = useTableDetail(schema, table);
  const navigate = useNavigate();
  return (
    <QueryState query={detail}>
      {(t) => (
        <div className="stack">
          <PageHeader
            breadcrumb={
              <>
                <Link to="/catalog">Catalog</Link> / {t.schema}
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
                onClick={() =>
                  navigate("/sql", {
                    state: {
                      sql: `select * from ${quoteIdent(t.schema)}.${quoteIdent(t.name)} limit 100`,
                    },
                  })
                }
              >
                <Icon name="sql" /> Open in SQL editor
              </button>
            }
          />
          <div className="tabs" role="tablist">
            {(["columns", "preview", "snapshots"] as const).map((name) => (
              <button
                key={name}
                type="button"
                role="tab"
                aria-selected={tab === name}
                className={`tab${tab === name ? " active" : ""}`}
                onClick={() => setTab(name)}
              >
                {name[0]?.toUpperCase()}
                {name.slice(1)}
              </button>
            ))}
          </div>
          <div className="panel">
            {tab === "columns" ? (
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
            ) : tab === "preview" ? (
              <Preview schema={t.schema} table={t.name} />
            ) : (
              <Snapshots schema={t.schema} table={t.name} />
            )}
          </div>
        </div>
      )}
    </QueryState>
  );
}

export function CatalogPage() {
  const { schema, table } = useParams();
  const schemas = useSchemas();
  return (
    <div className="page page-split">
      <aside className="split-side panel">
        <div className="split-side-head">
          <strong>Lake</strong>
        </div>
        <QueryState query={schemas}>
          {(items) => (
            <ul className="tree">
              {items.map((s) => (
                <SchemaNode
                  key={s.name}
                  schema={s}
                  defaultOpen={s.name === schema || (!schema && s.table_count > 0 && s.name !== "platybus_meta")}
                />
              ))}
            </ul>
          )}
        </QueryState>
      </aside>
      <section className="split-main">
        {schema && table ? (
          <TableDetailView key={`${schema}.${table}`} schema={schema} table={table} />
        ) : (
          <>
            <PageHeader title="Catalog" subtitle="Schemas and tables in the lake" />
            <EmptyState title="Select a table">
              Pick a table on the left to see its columns, a data preview and its snapshots.
            </EmptyState>
          </>
        )}
      </section>
    </div>
  );
}
