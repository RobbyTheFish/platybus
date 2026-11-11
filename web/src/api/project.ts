/**
 * Project scope. Everything inside a project lives under `/api/projects/{id}/...` on the
 * server and under `/p/{id}/...` in the UI; hooks read the current project id from this
 * context, so every request and every query key carries it.
 */
import { createContext, useCallback, useContext } from "react";

export const ProjectContext = createContext<string | null>(null);

/** Id of the project the current page belongs to. */
export function useProjectId(): string {
  const id = useContext(ProjectContext);
  if (id === null) throw new Error("useProjectId outside of a project route");
  return id;
}

/** API path of a project resource: `projectApi("shop", "/sql")`. */
export function projectApi(projectId: string, sub = ""): string {
  return `/api/projects/${encodeURIComponent(projectId)}${sub}`;
}

/** Query key of a project resource; the project id is always part of the key. */
export function projectKey(projectId: string, ...parts: unknown[]): unknown[] {
  return ["project", projectId, ...parts];
}

/** UI path of a project page: `projectPath("shop", "/sql")` → `/p/shop/sql`. */
export function projectPath(projectId: string, sub = ""): string {
  return `/p/${encodeURIComponent(projectId)}${sub}`;
}

/** `(sub) => /p/<current project><sub>` for links and navigation. */
export function useProjectPath(): (sub?: string) => string {
  const id = useProjectId();
  return useCallback((sub = "") => projectPath(id, sub), [id]);
}
