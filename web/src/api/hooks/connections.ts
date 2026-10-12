import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type {
  ConnectionCreate,
  ConnectionCreated,
  ConnectionObjects,
  ConnectionSummary,
  ConnectionTestResult,
  Connector,
} from "../types";

export const connectionKeys = {
  list: ["connections"] as const,
  connectors: ["connectors"] as const,
  objects: (name: string, prefix: string) => ["connections", name, "objects", prefix] as const,
};

export function useConnections() {
  return useQuery({
    queryKey: connectionKeys.list,
    queryFn: ({ signal }) => api<ConnectionSummary[]>("/api/connections", { signal }),
  });
}

/** Connectors of the installed plugins with the form fields to add a connection. */
export function useConnectors(enabled = true) {
  return useQuery({
    queryKey: connectionKeys.connectors,
    queryFn: ({ signal }) => api<Connector[]>("/api/connectors", { signal }),
    enabled,
    staleTime: 5 * 60_000,
  });
}

export function useTestConnection() {
  return useMutation({
    mutationFn: (name: string) =>
      api<ConnectionTestResult>(`/api/connections/${encodeURIComponent(name)}:test`, {
        method: "POST",
      }),
  });
}

export function useCreateConnection() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: ConnectionCreate) =>
      api<ConnectionCreated>("/api/connections", { method: "POST", body }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: connectionKeys.list });
      // attached connections show up as catalogs in the SQL editor completion
      void client.invalidateQueries({ queryKey: ["catalog"] });
    },
  });
}

export function useDeleteConnection() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: string) =>
      api<void>(`/api/connections/${encodeURIComponent(name)}`, { method: "DELETE" }),
    onSuccess: () => void client.invalidateQueries({ queryKey: connectionKeys.list }),
  });
}

/** Tables (databases) or object keys (stores) of a connection. */
export function useConnectionObjects(name: string | null, prefix: string) {
  return useQuery({
    queryKey: connectionKeys.objects(name ?? "", prefix),
    queryFn: ({ signal }) =>
      api<ConnectionObjects>(`/api/connections/${encodeURIComponent(name ?? "")}/objects`, {
        query: { prefix },
        signal,
      }),
    enabled: name !== null,
    staleTime: 0,
    retry: false,
  });
}
