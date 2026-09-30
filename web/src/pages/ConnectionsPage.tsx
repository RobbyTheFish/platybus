import { useState } from "react";

import { useConnections, useTestConnection } from "../api/hooks/connections";
import type { ConnectionTestResult } from "../api/types";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, QueryState } from "../components/States";
import { errorMessage } from "../lib/errors";
import { formatMs } from "../lib/format";

type TestState = { pending: true } | { pending: false; result?: ConnectionTestResult; error?: string };

export function ConnectionsPage() {
  const connections = useConnections();
  const test = useTestConnection();
  const [results, setResults] = useState<Record<string, TestState>>({});

  const runTest = (name: string) => {
    setResults((r) => ({ ...r, [name]: { pending: true } }));
    test.mutate(name, {
      onSuccess: (result) => setResults((r) => ({ ...r, [name]: { pending: false, result } })),
      onError: (err) => setResults((r) => ({ ...r, [name]: { pending: false, error: errorMessage(err) } })),
    });
  };

  return (
    <div className="page">
      <PageHeader title="Connections" subtitle="External sources and stores from connections.yml" />
      <QueryState query={connections} feature="Connections">
        {(items) =>
          items.length === 0 ? (
            <EmptyState title="No connections">
              Add one with <code>platybus connect add NAME URL</code>.
            </EmptyState>
          ) : (
            <div className="panel">
              <div className="grid-scroll">
                <table className="data-grid">
                  <thead>
                    <tr>
                      <th>Name</th>
                      <th>Scheme</th>
                      <th>URL</th>
                      <th>Test</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((c) => {
                      const state = results[c.name];
                      return (
                        <tr key={c.name}>
                          <td>
                            <span className="mono strong">{c.name}</span>
                            {c.description ? <div className="muted small">{c.description}</div> : null}
                          </td>
                          <td>
                            <span className="chip chip-sm">{c.scheme}</span>
                          </td>
                          <td className="mono small url-cell">{c.url}</td>
                          <td className="test-cell">
                            <button
                              type="button"
                              className="btn btn-sm"
                              disabled={state?.pending === true}
                              onClick={() => runTest(c.name)}
                            >
                              {state?.pending ? <span className="spinner spinner-xs" /> : <Icon name="bolt" size={12} />}
                              Test
                            </button>
                            {state && !state.pending ? (
                              state.result ? (
                                <span className={state.result.ok ? "test-ok" : "test-fail"}>
                                  <Icon name={state.result.ok ? "check" : "alert"} size={12} />{" "}
                                  {state.result.ok ? "OK" : "Failed"} · {formatMs(state.result.latency_ms)}
                                  <span className="muted small"> {state.result.message}</span>
                                </span>
                              ) : (
                                <span className="test-fail">
                                  <Icon name="alert" size={12} /> {state.error}
                                </span>
                              )
                            ) : null}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )
        }
      </QueryState>
    </div>
  );
}
