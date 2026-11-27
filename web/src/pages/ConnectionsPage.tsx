import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router";

import { useProjectPath } from "../api/project";

import {
  useConnections,
  useConnectors,
  useDeleteConnection,
  useTestConnection,
} from "../api/hooks/connections";
import type { ConnectionSummary, ConnectionTestResult, Connector } from "../api/types";
import { ConfirmDialog } from "../components/Dialog";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, QueryState } from "../components/States";
import { AddConnectionDialog } from "../connections/AddConnectionDialog";
import { BrowseDialog } from "../connections/BrowseDialog";
import { CheckStatus } from "../connections/CheckResult";
import { starterSql } from "../connections/form";
import { errorMessage } from "../lib/errors";

type TestState = { pending: true } | { pending: false; result?: ConnectionTestResult; error?: string };

function TestCell({ state }: { state: TestState | undefined }) {
  if (!state) return <span className="muted">not tested</span>;
  if (state.pending) {
    return (
      <span className="muted">
        <span className="spinner spinner-xs" /> testing…
      </span>
    );
  }
  if (state.result) {
    return (
      <span className="test-cell" title={state.result.message}>
        <CheckStatus check={state.result} />
        {state.result.ok ? null : <span className="muted small test-message">{state.result.message}</span>}
      </span>
    );
  }
  return (
    <span className="test-fail">
      <Icon name="alert" size={12} /> {state.error}
    </span>
  );
}

function Row({
  connection,
  connector,
  state,
  onTest,
  onBrowse,
  onDelete,
}: {
  connection: ConnectionSummary;
  connector: Connector | undefined;
  state: TestState | undefined;
  onTest: () => void;
  onBrowse: () => void;
  onDelete: () => void;
}) {
  return (
    <tr>
      <td>
        <span className="mono strong">{connection.name}</span>
        {connection.description ? <div className="muted small">{connection.description}</div> : null}
      </td>
      <td>
        <span className="chip chip-sm">{connection.scheme}</span>
        {connector ? (
          <div className="muted small" title={`Provided by the ${connector.plugin} plugin`}>
            {connector.plugin} plugin
          </div>
        ) : (
          <div className="small test-fail" title="No installed connector plugin handles this scheme">
            no plugin
          </div>
        )}
      </td>
      <td className="mono small url-cell" title={connection.url}>
        {connection.url}
      </td>
      <td>
        <TestCell state={state} />
      </td>
      <td className="right">
        <span className="row-actions">
          <button type="button" className="btn btn-sm" disabled={state?.pending === true} onClick={onTest}>
            <Icon name="bolt" size={12} /> Test
          </button>
          <button type="button" className="btn btn-sm" onClick={onBrowse}>
            <Icon name="folder" size={12} /> Browse
          </button>
          <button
            type="button"
            className="btn btn-sm btn-ghost btn-icon"
            aria-label={`Delete ${connection.name}`}
            title="Delete"
            onClick={onDelete}
          >
            <Icon name="trash" size={12} />
          </button>
        </span>
      </td>
    </tr>
  );
}

export function ConnectionsPage() {
  const connections = useConnections();
  const connectors = useConnectors();
  const test = useTestConnection();
  const remove = useDeleteConnection();
  const navigate = useNavigate();
  const path = useProjectPath();
  const [results, setResults] = useState<Record<string, TestState>>({});
  const [adding, setAdding] = useState(false);
  const [browsing, setBrowsing] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);

  const byScheme = useMemo(() => {
    const map = new Map<string, Connector>();
    for (const connector of connectors.data ?? []) {
      for (const scheme of connector.schemes) map.set(scheme, connector);
    }
    return map;
  }, [connectors.data]);

  const runTest = (name: string) => {
    setResults((r) => ({ ...r, [name]: { pending: true } }));
    test.mutate(name, {
      onSuccess: (result) => setResults((r) => ({ ...r, [name]: { pending: false, result } })),
      onError: (err) => setResults((r) => ({ ...r, [name]: { pending: false, error: errorMessage(err) } })),
    });
  };

  const addButton = (
    <button type="button" className="btn btn-primary" onClick={() => setAdding(true)}>
      <Icon name="plus" /> Add source
    </button>
  );

  return (
    <div className="page">
      <PageHeader
        title="Sources"
        subtitle={
          <>
            External systems this project reads from: databases, object stores, files (
            <code>connections.yml</code>). Load them into the store with{" "}
            <Link to={path("/ingestion")}>ingestion jobs</Link>.
          </>
        }
        actions={connections.data && connections.data.length > 0 ? addButton : null}
      />
      <QueryState query={connections} feature="Connections">
        {(items) =>
          items.length === 0 ? (
            <EmptyState title="No sources yet">
              Connect a database, an object store or a folder of files, then create an ingestion job to load
              it into the project&apos;s store.
              <div className="empty-actions">{addButton}</div>
            </EmptyState>
          ) : (
            <div className="panel panel-flush">
              <div className="grid-scroll">
                <table className="data-grid" aria-label="Sources">
                  <thead>
                    <tr>
                      <th scope="col">Name</th>
                      <th scope="col">Type</th>
                      <th scope="col">URL</th>
                      <th scope="col">Last test</th>
                      <th scope="col"><span className="visually-hidden">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((c) => (
                      <Row
                        key={c.name}
                        connection={c}
                        connector={byScheme.get(c.scheme)}
                        state={results[c.name]}
                        onTest={() => runTest(c.name)}
                        onBrowse={() => setBrowsing(c.name)}
                        onDelete={() => {
                          remove.reset();
                          setDeleting(c.name);
                        }}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )
        }
      </QueryState>

      <AddConnectionDialog
        open={adding}
        onClose={() => setAdding(false)}
        onCreated={(created) => {
          const check = created.check;
          setResults((r) => {
            const next = { ...r };
            if (check) next[created.connection.name] = { pending: false, result: check };
            else delete next[created.connection.name];
            return next;
          });
        }}
        onQuery={(name) => navigate(path("/sql"), { state: { sql: starterSql(name) } })}
        onBrowse={(name) => {
          setAdding(false);
          setBrowsing(name);
        }}
      />
      <BrowseDialog name={browsing} onClose={() => setBrowsing(null)} />
      <ConfirmDialog
        open={deleting !== null}
        title="Delete source"
        confirmLabel="Delete"
        danger
        pending={remove.isPending}
        error={remove.error ? <ErrorState error={remove.error} title="Could not delete" compact /> : null}
        onClose={() => setDeleting(null)}
        onConfirm={() => {
          if (deleting === null) return;
          const name = deleting;
          remove.mutate(name, {
            onSuccess: () => {
              setDeleting(null);
              setResults((r) => {
                const next = { ...r };
                delete next[name];
                return next;
              });
            },
          });
        }}
      >
        <p>
          Remove <span className="mono strong">{deleting}</span> from <code>connections.yml</code>? Pipelines and
          queries that use it will stop working.
        </p>
        <p className="muted small">
          Its secrets stay in the project&apos;s <code>.env</code> file — remove them there by hand if they are
          no longer needed.
        </p>
      </ConfirmDialog>
    </div>
  );
}
