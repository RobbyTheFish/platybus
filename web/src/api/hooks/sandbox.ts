import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, isApiError } from "../client";
import type { SandboxLogs, SandboxPreset, SandboxStatus } from "../types";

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

/** Containers are still coming up: keep polling until running or error. */
export function isSettling(status: SandboxStatus | undefined): boolean {
  if (!status) return false;
  return status.state === "starting" || status.services.some((s) => s.state === "starting");
}

export function useSandbox(options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: sandboxKeys.status,
    queryFn: ({ signal }) => api<SandboxStatus>("/api/sandbox", { signal }),
    enabled: options.enabled ?? true,
    retry: false,
    refetchInterval: (query) => (isSettling(query.state.data) ? SANDBOX_POLL_MS : false),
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
    /** Stop the whole sandbox, or only `services` (and their on-demand dependencies). */
    mutationFn: ({ volumes = false, services }: { volumes?: boolean; services?: string[] }) =>
      api<SandboxStatus>("/api/sandbox:stop", {
        method: "POST",
        body: services ? { volumes, services } : { volumes },
      }),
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

/** Services of a preset that are not up (running and healthy) right now. */
export function missingServices(preset: SandboxPreset, status: SandboxStatus | undefined): string[] {
  const up = new Set(
    (status?.services ?? []).filter((s) => s.state === "running" && s.healthy).map((s) => s.name),
  );
  return preset.services.filter((name) => !up.has(name));
}
