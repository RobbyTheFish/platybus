import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, isApiError } from "../client";
import type { SandboxLogs, SandboxStatus } from "../types";

export const sandboxKeys = {
  status: ["sandbox"] as const,
  logs: (service: string, tail: number) => ["sandbox", "logs", service, tail] as const,
};

/** Poll interval while containers are coming up (image pulls can take minutes). */
export const SANDBOX_POLL_MS = 2000;

/** The sandbox API is missing on this server build (404 on `/api/sandbox`). */
export function isSandboxMissing(error: unknown): boolean {
  return isApiError(error) && error.status === 404;
}

export function useSandbox(options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: sandboxKeys.status,
    queryFn: ({ signal }) => api<SandboxStatus>("/api/sandbox", { signal }),
    enabled: options.enabled ?? true,
    retry: false,
    refetchInterval: (query) => (query.state.data?.state === "starting" ? SANDBOX_POLL_MS : false),
  });
}

export function useStartSandbox() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (services?: string[]) =>
      api<SandboxStatus>("/api/sandbox:start", { method: "POST", body: services ? { services } : {} }),
    onSuccess: (status) => client.setQueryData(sandboxKeys.status, status),
  });
}

export function useStopSandbox() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (volumes: boolean) =>
      api<SandboxStatus>("/api/sandbox:stop", { method: "POST", body: { volumes } }),
    onSuccess: (status) => client.setQueryData(sandboxKeys.status, status),
  });
}

export function useSandboxLogs(service: string | null, tail = 200) {
  return useQuery({
    queryKey: sandboxKeys.logs(service ?? "", tail),
    queryFn: ({ signal }) =>
      api<SandboxLogs>("/api/sandbox/logs", { query: { service: service ?? "", tail }, signal }),
    enabled: service !== null,
    staleTime: 0,
    retry: false,
  });
}
