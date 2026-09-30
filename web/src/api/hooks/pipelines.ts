import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type {
  ModelSummary,
  PipelineDetail,
  PipelineSummary,
  RunAccepted,
  RunDetail,
  RunPipelineRequest,
  RunStatus,
  RunSummary,
  RunsQuery,
} from "../types";

const ACTIVE: ReadonlySet<RunStatus> = new Set(["queued", "running"]);

export function isActive(status: RunStatus): boolean {
  return ACTIVE.has(status);
}

export const pipelineKeys = {
  list: ["pipelines"] as const,
  detail: (name: string) => ["pipelines", name] as const,
  runs: (query: RunsQuery) => ["runs", query] as const,
  run: (id: string) => ["run", id] as const,
  models: ["models"] as const,
};

export function usePipelines() {
  return useQuery({
    queryKey: pipelineKeys.list,
    queryFn: ({ signal }) => api<PipelineSummary[]>("/api/pipelines", { signal }),
    refetchInterval: (query) =>
      query.state.data?.some((p) => p.last_run && isActive(p.last_run.status)) ? 2000 : 30_000,
  });
}

export function usePipeline(name: string | undefined) {
  return useQuery({
    queryKey: pipelineKeys.detail(name ?? ""),
    queryFn: ({ signal }) =>
      api<PipelineDetail>(`/api/pipelines/${encodeURIComponent(name ?? "")}`, { signal }),
    enabled: Boolean(name),
  });
}

export function useRuns(query: RunsQuery = {}) {
  return useQuery({
    queryKey: pipelineKeys.runs(query),
    queryFn: ({ signal }) =>
      api<RunSummary[]>("/api/runs", {
        query: { pipeline: query.pipeline, status: query.status, limit: query.limit },
        signal,
      }),
    // poll quickly while something is running, slowly otherwise
    refetchInterval: (q) => (q.state.data?.some((r) => isActive(r.status)) ? 2000 : 15_000),
  });
}

export function useRun(id: string | undefined) {
  return useQuery({
    queryKey: pipelineKeys.run(id ?? ""),
    queryFn: ({ signal }) =>
      api<RunDetail>(`/api/runs/${encodeURIComponent(id ?? "")}`, { signal }),
    enabled: Boolean(id),
    refetchInterval: (q) => (q.state.data && isActive(q.state.data.status) ? 1500 : false),
  });
}

export function useModels() {
  return useQuery({
    queryKey: pipelineKeys.models,
    queryFn: ({ signal }) => api<ModelSummary[]>("/api/models", { signal }),
  });
}

export function useRunPipeline() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, request }: { name: string; request?: RunPipelineRequest }) =>
      api<RunAccepted>(`/api/pipelines/${encodeURIComponent(name)}:run`, {
        method: "POST",
        body: request ?? {},
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["runs"] });
      void client.invalidateQueries({ queryKey: pipelineKeys.list });
    },
  });
}
