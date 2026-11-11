import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import { projectApi, projectKey, useProjectId } from "../project";
import type {
  ConnectionCreate,
  ConnectionCreated,
  ConnectionObjects,
  ConnectionSummary,
  ConnectionTestResult,
  Connector,
} from "../types";
import { catalogKeys } from "./catalog";
import { hubKeys } from "./hub";

export const connectionKeys = {
  list: (project: string) => projectKey(project, "connections"),
  connectors: (project: string) => projectKey(project, "connectors"),
  objects: (project: string, name: string, prefix: string) =>
    projectKey(project, "connections", name, "objects", prefix),
};

export function useConnections() {
  const project = useProjectId();
  return useQuery({
    queryKey: connectionKeys.list(project),
    queryFn: ({ signal }) => api<ConnectionSummary[]>(projectApi(project, "/connections"), { signal }),
  });
}

/** Connectors of the installed plugins with the form fields to add a connection. */
export function useConnectors(enabled = true) {
  const project = useProjectId();
  return useQuery({
    queryKey: connectionKeys.connectors(project),
    queryFn: ({ signal }) => api<Connector[]>(projectApi(project, "/connectors"), { signal }),
    enabled,
    staleTime: 5 * 60_000,
  });
}

export function useTestConnection() {
  const project = useProjectId();
  return useMutation({
    mutationFn: (name: string) =>
      api<ConnectionTestResult>(projectApi(project, `/connections/${encodeURIComponent(name)}:test`), {
        method: "POST",
      }),
  });
}

export function useCreateConnection() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: ConnectionCreate) =>
      api<ConnectionCreated>(projectApi(project, "/connections"), { method: "POST", body }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: connectionKeys.list(project) });
      // attached connections show up as catalogs in the SQL editor completion
      void client.invalidateQueries({ queryKey: catalogKeys.all(project) });
      void client.invalidateQueries({ queryKey: hubKeys.project(project) });
    },
  });
}

export function useDeleteConnection() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: string) =>
      api<void>(projectApi(project, `/connections/${encodeURIComponent(name)}`), { method: "DELETE" }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: connectionKeys.list(project) });
      void client.invalidateQueries({ queryKey: hubKeys.project(project) });
    },
  });
}

/** Tables (databases) or object keys (stores) of a connection. */
export function useConnectionObjects(name: string | null, prefix: string) {
  const project = useProjectId();
  return useQuery({
    queryKey: connectionKeys.objects(project, name ?? "", prefix),
    queryFn: ({ signal }) =>
      api<ConnectionObjects>(projectApi(project, `/connections/${encodeURIComponent(name ?? "")}/objects`), {
        query: { prefix },
        signal,
      }),
    enabled: name !== null,
    staleTime: 0,
    retry: false,
  });
}
