import { Link, Outlet, useParams } from "react-router";

import { isApiError } from "../api/client";
import { useProject } from "../api/hooks/hub";
import { ProjectContext, projectPath } from "../api/project";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState } from "../components/States";
import { errorMessage } from "../lib/errors";

/**
 * Everything under `/p/:project`: provides the project id to every hook below (so each
 * request and query key carries it) and explains an unknown or broken project.
 *
 * A project in `error` (a store that cannot be attached, an invalid config file) still
 * renders its pages: Files and Store are how it gets fixed.
 */
export function ProjectScope() {
  const { project = "" } = useParams();
  const detail = useProject(project);

  if (isApiError(detail.error) && detail.error.status === 404 && !detail.error.isMissingEndpoint) {
    return (
      <div className="page">
        <PageHeader title="Project not found" />
        <EmptyState title={`There is no project “${project}” on this hub`}>
          It may have been deleted, or the address is mistyped.
          <div className="empty-actions">
            <Link className="btn btn-primary" to="/">
              All projects
            </Link>
          </div>
        </EmptyState>
      </div>
    );
  }

  const broken = detail.data?.status === "error" ? detail.data.error : null;
  return (
    <ProjectContext.Provider value={project}>
      {broken || detail.error ? (
        <div className="project-banner notice notice-error" role="alert">
          <div className="notice-title">
            <Icon name="alert" />
            {broken ? "This project cannot be opened" : "Could not load the project"}
          </div>
          <pre className="notice-message">{broken ?? errorMessage(detail.error)}</pre>
          {broken ? (
            <p className="notice-text">
              Fix it in <Link to={projectPath(project, "/files")}>Files</Link> or{" "}
              <Link to={projectPath(project, "/stores")}>Stores</Link>.
            </p>
          ) : null}
        </div>
      ) : null}
      {/* a fresh subtree per project: no page state leaks from one project to another */}
      <div className="project-outlet" key={project}>
        <Outlet />
      </div>
    </ProjectContext.Provider>
  );
}
