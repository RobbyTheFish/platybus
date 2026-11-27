import { useState } from "react";
import { Link } from "react-router";

import { useDeleteProject, useProjects } from "../api/hooks/hub";
import { projectPath } from "../api/project";
import type { ProjectSummary } from "../api/types";
import { Dialog } from "../components/Dialog";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, QueryState } from "../components/States";

function matches(project: ProjectSummary, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return [
    project.id,
    project.title,
    project.description ?? "",
    project.store?.type ?? "",
    project.transform ?? "",
    ...Object.entries(project.labels).map(([k, v]) => `${k}:${v}`),
  ].some((text) => text.toLowerCase().includes(q));
}

export function Labels({ labels }: { labels: Record<string, string> }) {
  const entries = Object.entries(labels);
  if (entries.length === 0) return null;
  return (
    <span className="labels">
      {entries.map(([k, v]) => (
        <span key={k} className="chip chip-sm label-chip">
          {k}
          {v ? `: ${v}` : ""}
        </span>
      ))}
    </span>
  );
}

export function ProjectStatus({ project }: { project: ProjectSummary }) {
  if (project.status === "error") {
    return (
      <span className="badge badge-failed" title={project.error ?? undefined}>
        <Icon name="alert" size={12} /> error
      </span>
    );
  }
  if (project.status === "ready") {
    return (
      <span className="badge badge-success">
        <Icon name="check" size={12} /> open
      </span>
    );
  }
  return <span className="badge badge-queued">closed</span>;
}

/** Deleting a project removes its directory: the user types the id to confirm. */
export function DeleteProjectDialog({
  project,
  onClose,
  onDeleted,
}: {
  project: ProjectSummary | null;
  onClose: () => void;
  onDeleted?: () => void;
}) {
  const remove = useDeleteProject();
  const [typed, setTyped] = useState("");
  const close = () => {
    setTyped("");
    remove.reset();
    onClose();
  };
  return (
    <Dialog
      open={project !== null}
      onClose={close}
      title="Delete project"
      footer={
        <>
          <button type="button" className="btn" onClick={close}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-danger"
            disabled={!project || typed !== project.id || remove.isPending}
            onClick={() =>
              project &&
              remove.mutate(project.id, {
                onSuccess: () => {
                  setTyped("");
                  onClose();
                  onDeleted?.();
                },
              })
            }
          >
            {remove.isPending ? <span className="spinner spinner-xs" /> : null}
            Delete project
          </button>
        </>
      }
    >
      {project ? (
        <div className="stack">
          <p>
            This deletes the directory of <span className="strong">{project.title}</span> with its pipelines, models,
            files and local data. Data in external stores (a Postgres warehouse, an object store) is not touched.
            This cannot be undone.
          </p>
          {project.external ? (
            <p className="test-fail small">
              This project is registered from outside the hub and cannot be deleted from here.
            </p>
          ) : null}
          <label className="field">
            <span className="field-label">
              Type <span className="mono strong">{project.id}</span> to confirm
            </span>
            <input
              className="input mono"
              aria-label="Project id to confirm"
              autoComplete="off"
              spellCheck={false}
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              autoFocus
            />
          </label>
          {remove.error ? <ErrorState error={remove.error} title="Could not delete the project" compact /> : null}
        </div>
      ) : null}
    </Dialog>
  );
}

/** The hub's home: every project with its store, engine and status. */
export function HomePage() {
  const projects = useProjects();
  const [query, setQuery] = useState("");
  const [deleting, setDeleting] = useState<ProjectSummary | null>(null);

  const create = (
    <Link className="btn btn-primary" to="/new">
      <Icon name="plus" /> Create project
    </Link>
  );

  return (
    <div className="page">
      <PageHeader
        title="Projects"
        subtitle="Each project has its own stores, sources, ingestion jobs, models and dashboards."
        actions={projects.data && projects.data.length > 0 ? create : null}
      />
      <QueryState query={projects} feature="Projects">
        {(items) => {
          if (items.length === 0) {
            return (
              <EmptyState title="No projects yet">
                A project is a data platform of its own: pick where tables live (a lakehouse or a warehouse), how
                models are built, and which sources to load.
                <div className="empty-actions">{create}</div>
              </EmptyState>
            );
          }
          const visible = items.filter((p) => matches(p, query));
          return (
            <div className="stack">
              <div className="toolbar">
                <input
                  className="input input-search"
                  type="search"
                  aria-label="Search projects"
                  placeholder="Search by id, name, store, label…"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
                <span className="muted small">
                  {visible.length} of {items.length}
                </span>
              </div>
              <div className="panel panel-flush">
                <div className="grid-scroll">
                  <table className="data-grid" aria-label="Projects">
                    <thead>
                      <tr>
                        <th scope="col">Project</th>
                        <th scope="col">Id</th>
                        <th scope="col">Store</th>
                        <th scope="col">Engine</th>
                        <th scope="col">Status</th>
                        <th scope="col">Labels</th>
                        <th scope="col"><span className="visually-hidden">Actions</span></th>
                      </tr>
                    </thead>
                    <tbody>
                      {visible.length === 0 ? (
                        <tr>
                          <td colSpan={7} className="muted">
                            No project matches “{query}”.
                          </td>
                        </tr>
                      ) : null}
                      {visible.map((p) => (
                        <tr key={p.id}>
                          <td>
                            <Link to={projectPath(p.id)} className="strong">
                              {p.title}
                            </Link>
                            {p.description ? <div className="muted small">{p.description}</div> : null}
                            {p.status === "error" && p.error ? (
                              <div className="small test-fail wrap" title={p.error}>
                                {p.error}
                              </div>
                            ) : null}
                          </td>
                          <td className="mono small">{p.id}</td>
                          <td>
                            {p.store ? (
                              <>
                                <span className="mono">{p.store.name}</span>{" "}
                                <span className="chip chip-sm">{p.store.type}</span>
                              </>
                            ) : (
                              <span className="muted">—</span>
                            )}
                          </td>
                          <td>{p.transform ? <span className="chip chip-sm">{p.transform}</span> : <span className="muted">—</span>}</td>
                          <td>
                            <ProjectStatus project={p} />
                          </td>
                          <td>
                            <Labels labels={p.labels} />
                          </td>
                          <td className="right">
                            <button
                              type="button"
                              className="btn btn-sm btn-ghost btn-icon"
                              aria-label={`Delete project ${p.id}`}
                              title={p.external ? "Registered from outside the hub" : "Delete"}
                              disabled={p.external}
                              onClick={() => setDeleting(p)}
                            >
                              <Icon name="trash" size={12} />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          );
        }}
      </QueryState>
      <DeleteProjectDialog project={deleting} onClose={() => setDeleting(null)} />
    </div>
  );
}
