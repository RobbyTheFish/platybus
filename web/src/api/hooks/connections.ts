import { useMutation, useQuery } from "@tanstack/react-query";

import { api } from "../client";
import type { ConnectionSummary, ConnectionTestResult } from "../types";

export function useConnections() {
  return useQuery({
    queryKey: ["connections"],
    queryFn: ({ signal }) => api<ConnectionSummary[]>("/api/connections", { signal }),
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
