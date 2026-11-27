import { Link } from "react-router";

import { usePipelines } from "../api/hooks/pipelines";
import { useProjectPath } from "../api/project";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, QueryState } from "../components/States";
import { isIngestionJob } from "../ingestion/spec";
import { LastRun, RunButton, ScheduleCell } from "./PipelinesPage";

export function IngestionJobsPage() {
  const pipelines = usePipelines();
  const path = useProjectPath();
  const create = (
    <Link className="btn btn-primary" to={path("/ingestion/new")}>
      <Icon name="plus" /> New ingestion job
    </Link>
  );
  return (
    <div className="page">
      <PageHeader
        title="Ingestion jobs"
        subtitle={
          <>
            Load tables and files from <Link to={path("/sources")}>sources</Link> into the project&apos;s store, on demand
            or on a schedule.
          </>
        }
        actions={create}
      />
      <QueryState query={pipelines} feature="Pipelines">
        {(all) => {
          const jobs = all.filter(isIngestionJob);
          if (jobs.length === 0) {
            return (
              <EmptyState title="No ingestion jobs yet">
                An ingestion job copies tables or files from a source into <code>raw.*</code> tables: fully, appending,
                incrementally by a cursor column, or merging on a key.
                <div className="empty-actions">{create}</div>
              </EmptyState>
            );
          }
          return (
            <div className="panel panel-flush">
              <div className="grid-scroll">
                <table className="data-grid" aria-label="Ingestion jobs">
                  <thead>
                    <tr>
                      <th scope="col">Job</th>
                      <th scope="col">Loads</th>
                      <th scope="col">Schedule</th>
                      <th scope="col">Last run</th>
                      <th scope="col"><span className="visually-hidden">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {jobs.map((p) => (
                      <tr key={p.name}>
                        <td>
                          <Link to={path(`/pipelines/${encodeURIComponent(p.name)}`)} className="mono strong">
                            {p.name}
                          </Link>
                          {p.description ? <div className="muted small">{p.description}</div> : null}
                          {p.error ? (
                            <div className="small test-fail wrap" title={p.error}>
                              <Icon name="alert" size={11} /> {p.error}
                            </div>
                          ) : null}
                        </td>
                        <td className="small">
                          {p.steps.extract} table{p.steps.extract === 1 ? "" : "s"}
                          {p.steps.models > 0 ? <span className="muted"> · {p.steps.models} models</span> : null}
                        </td>
                        <td>
                          <ScheduleCell p={p} />
                        </td>
                        <td>
                          <LastRun run={p.last_run} />
                        </td>
                        <td className="right">
                          <span className="row-actions">
                            <Link
                              className="btn btn-sm"
                              to={path(`/ingestion/${encodeURIComponent(p.name)}/edit`)}
                              aria-label={`Edit ${p.name}`}
                            >
                              <Icon name="edit" size={12} /> Edit
                            </Link>
                            <RunButton name={p.name} compact />
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          );
        }}
      </QueryState>
    </div>
  );
}
