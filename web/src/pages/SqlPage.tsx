import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router";

import { downloadBlob, isApiError } from "../api/client";
import { useCatalogColumns } from "../api/hooks/catalog";
import { cancelQuery, exportSql, newQueryId, runSql, type ExportFormat } from "../api/hooks/sql";
import { useStores } from "../api/hooks/stores";
import { useProjectId } from "../api/project";
import type { SqlResponse, Store } from "../api/types";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { ResultsGrid } from "../components/ResultsGrid";
import { ErrorState } from "../components/States";
import { formatDateTime, formatMs, formatNumber } from "../lib/format";
import { SqlEditor } from "../sql/SqlEditor";
import { addHistory, clearHistory, loadHistory, type HistoryEntry } from "../sql/history";

const DRAFT_PREFIX = "platybus.sql.draft";
const DEFAULT_SQL = "-- Ctrl/Cmd+Enter runs the query (or the selection)\nselect 42 as answer";
const ROW_LIMITS = [100, 1000, 10000, 100000];

function draftKey(project: string): string {
  return `${DRAFT_PREFIX}.${project}`;
}

function readDraft(project: string): string {
  try {
    return localStorage.getItem(draftKey(project)) ?? DEFAULT_SQL;
  } catch {
    return DEFAULT_SQL;
  }
}

/** How tables of each store are addressed: the primary store is the default catalog. */
function SqlHint({ stores }: { stores: Store[] }) {
  const others = stores.filter((s) => !s.primary);
  const primary = stores.find((s) => s.primary);
  return (
    <>
      DuckDB SQL over the project&apos;s stores.{" "}
      {primary ? (
        <>
          Tables of <span className="mono">{primary.name}</span> (primary) are <code>schema.table</code>
        </>
      ) : (
        <>
          Tables are <code>schema.table</code>
        </>
      )}
      {others.length > 0 ? (
        <>
          ; other stores and sources are <code>store.schema.table</code> (
          {others.map((s, i) => (
            <span key={s.name}>
              {i > 0 ? ", " : ""}
              <span className="mono">{s.name}</span>
            </span>
          ))}
          )
        </>
      ) : null}
      . Tables autocomplete from the catalog.
    </>
  );
}

interface NavState {
  sql?: string;
  run?: boolean;
}

export default function SqlPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const project = useProjectId();
  const stores = useStores();
  const nav = (location.state ?? {}) as NavState;
  const [sql, setSql] = useState<string>(() => nav.sql ?? readDraft(project));
  const [selection, setSelection] = useState("");
  const [maxRows, setMaxRows] = useState(1000);
  const [result, setResult] = useState<SqlResponse | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [runningId, setRunningId] = useState<string | null>(null);
  const [exporting, setExporting] = useState<ExportFormat | null>(null);
  const [history, setHistory] = useState<HistoryEntry[]>(() => loadHistory(project));
  const [showHistory, setShowHistory] = useState(false);
  const tables = useCatalogColumns();
  const autoRan = useRef(false);

  useEffect(() => {
    try {
      localStorage.setItem(draftKey(project), sql);
    } catch {
      // ignore
    }
  }, [project, sql]);

  const run = useCallback(
    async (text: string) => {
      if (!text.trim() || runningId) return;
      const queryId = newQueryId();
      setRunningId(queryId);
      setError(null);
      try {
        const res = await runSql(project, { sql: text, max_rows: maxRows, query_id: queryId });
        setResult(res);
        setHistory(
          addHistory(project, {
            sql: text,
            at: new Date().toISOString(),
            ok: true,
            rows: res.row_count,
            elapsed_ms: res.elapsed_ms,
          }),
        );
      } catch (err) {
        setResult(null);
        setError(err);
        setHistory(addHistory(project, { sql: text, at: new Date().toISOString(), ok: false }));
      } finally {
        setRunningId(null);
      }
    },
    [maxRows, project, runningId],
  );

  // "Query this version" from the catalog navigates here with {sql, run: true}
  useEffect(() => {
    if (nav.sql && nav.run && !autoRan.current) {
      autoRan.current = true;
      void run(nav.sql);
      navigate(location.pathname, { replace: true, state: null });
    }
  }, [nav.sql, nav.run, run, navigate, location.pathname]);

  const cancel = async () => {
    if (runningId) await cancelQuery(project, runningId).catch(() => undefined);
  };

  const doExport = async (format: ExportFormat) => {
    const text = selection.trim() ? selection : sql;
    setExporting(format);
    setError(null);
    try {
      const blob = await exportSql(project, { sql: text, max_rows: 1_000_000 }, format);
      downloadBlob(blob, `result.${format}`);
    } catch (err) {
      setError(err);
    } finally {
      setExporting(null);
    }
  };

  const cancelled = isApiError(error) && error.code === "query_cancelled";
  const target = selection.trim() ? "selection" : "query";

  return (
    <div className="page page-sql">
      <PageHeader
        title="SQL editor"
        subtitle={<SqlHint stores={stores.data ?? []} />}
        actions={
          <button
            type="button"
            className={`btn${showHistory ? " active" : ""}`}
            onClick={() => setShowHistory((v) => !v)}
            aria-pressed={showHistory}
          >
            <Icon name="history" /> History
          </button>
        }
      />
      <div className={`sql-layout${showHistory ? " with-history" : ""}`}>
        <div className="sql-main">
          <div className="editor-panel panel">
            <SqlEditor
              value={sql}
              onChange={setSql}
              onRun={(text) => void run(text)}
              onSelectionChange={setSelection}
              tables={tables}
            />
          </div>
          <div className="toolbar">
            {runningId ? (
              <button type="button" className="btn btn-danger" onClick={() => void cancel()}>
                <Icon name="stop" /> Cancel
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void run(selection.trim() ? selection : sql)}
                title="Ctrl/Cmd+Enter"
              >
                <Icon name="play" /> Run {target}
              </button>
            )}
            <label className="inline-field">
              <span className="muted small">Row limit</span>
              <select
                className="input input-sm"
                value={maxRows}
                onChange={(e) => setMaxRows(Number(e.target.value))}
              >
                {ROW_LIMITS.map((n) => (
                  <option key={n} value={n}>
                    {formatNumber(n)}
                  </option>
                ))}
              </select>
            </label>
            <div className="toolbar-spacer" />
            <button
              type="button"
              className="btn btn-sm"
              disabled={exporting !== null}
              onClick={() => void doExport("csv")}
            >
              <Icon name="download" size={14} /> CSV
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={exporting !== null}
              onClick={() => void doExport("parquet")}
            >
              <Icon name="download" size={14} /> Parquet
            </button>
          </div>
          <div className="results panel" aria-live="polite">
            {runningId ? (
              <div className="results-status">
                <span className="spinner" /> Running…
              </div>
            ) : error ? (
              cancelled ? (
                <div className="results-status muted">Query cancelled.</div>
              ) : (
                <ErrorState error={error} title="Query failed" />
              )
            ) : result ? (
              <>
                <div className="results-status">
                  <span>
                    <strong>{formatNumber(result.row_count)}</strong> row
                    {result.row_count === 1 ? "" : "s"}
                  </span>
                  <span className="muted">{formatMs(result.elapsed_ms)}</span>
                  <span className="chip chip-sm">{result.statement_type}</span>
                  {result.truncated ? (
                    <span className="chip chip-warn">
                      truncated at {formatNumber(maxRows)} rows — raise the limit or export
                    </span>
                  ) : null}
                </div>
                <ResultsGrid columns={result.columns} rows={result.rows} pageSize={200} />
              </>
            ) : (
              <div className="results-status muted">Run a query to see results.</div>
            )}
          </div>
        </div>
        {showHistory ? (
          <aside className="history panel" aria-label="Query history">
            <div className="history-head">
              <strong>History</strong>
              {history.length ? (
                <button
                  type="button"
                  className="btn btn-ghost btn-xs"
                  onClick={() => {
                    clearHistory(project);
                    setHistory([]);
                  }}
                >
                  Clear
                </button>
              ) : null}
            </div>
            {history.length === 0 ? <p className="muted small">No queries yet.</p> : null}
            <ul className="history-list">
              {history.map((h) => (
                <li key={`${h.at}-${h.sql.length}`}>
                  <button type="button" className="history-item" onClick={() => setSql(h.sql)}>
                    <code>{h.sql.trim().slice(0, 240)}</code>
                    <span className="small muted">
                      {h.ok ? "✓" : "✕"} {formatDateTime(h.at)}
                      {h.ok && h.rows !== undefined ? ` · ${formatNumber(h.rows)} rows` : ""}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </aside>
        ) : null}
      </div>
      {exporting ? <p className="muted small">Exporting {exporting}…</p> : null}
    </div>
  );
}
