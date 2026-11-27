import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import { projectApi, projectKey } from "../project";
import type {
  Health,
  HubInfo,
  ProjectCreate,
  ProjectCreated,
  ProjectDetail,
  ProjectSummary,
  ProjectUpdate,
  ServiceCatalog,
} from "../types";

export const hubKeys = {
  hub: ["hub"] as const,
  health: ["health"] as const,
  projects: ["projects"] as const,
  services: ["services"] as const,
  /** Root of everything cached for one project. */
  projectRoot: (id: string) => projectKey(id),
  project: (id: string) => projectKey(id, "detail"),
};

export function useHub() {
  return useQuery({
    queryKey: hubKeys.hub,
    queryFn: ({ signal }) => api<HubInfo>("/api/hub", { signal }),
    staleTime: 60_000,
  });
}

export function useHealth() {
  return useQuery({
    queryKey: hubKeys.health,
    queryFn: ({ signal }) => api<Health>("/api/health", { signal }),
    staleTime: 60_000,
  });
}

export function useProjects() {
  return useQuery({
    queryKey: hubKeys.projects,
    queryFn: ({ signal }) => api<ProjectSummary[]>("/api/projects", { signal }),
  });
}

/** One project with its stores and counts (opens the project on the server). */
export function useProject(id: string | undefined) {
  return useQuery({
    queryKey: hubKeys.project(id ?? ""),
    queryFn: ({ signal }) => api<ProjectDetail>(projectApi(id ?? ""), { signal }),
    enabled: Boolean(id),
  });
}

/** The catalog of everything that can be enabled in a project. */
export function useServices() {
  return useQuery({
    queryKey: hubKeys.services,
    queryFn: ({ signal }) => api<ServiceCatalog>("/api/services", { signal }),
    staleTime: 5 * 60_000,
  });
}

export function useCreateProject() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: ProjectCreate) => api<ProjectCreated>("/api/projects", { method: "POST", body }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: hubKeys.projects });
      void client.invalidateQueries({ queryKey: hubKeys.hub });
    },
  });
}

export function useUpdateProject(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: ProjectUpdate) => api<ProjectSummary>(projectApi(id), { method: "PATCH", body }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: hubKeys.projects });
      void client.invalidateQueries({ queryKey: hubKeys.project(id) });
    },
  });
}

export function useDeleteProject() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api<void>(projectApi(id), { method: "DELETE", query: { purge: true } }),
    onSuccess: (_, id) => {
      // nothing cached for the deleted project may ever be shown again
      client.removeQueries({ queryKey: hubKeys.projectRoot(id) });
      void client.invalidateQueries({ queryKey: hubKeys.projects });
      void client.invalidateQueries({ queryKey: hubKeys.hub });
    },
  });
}
