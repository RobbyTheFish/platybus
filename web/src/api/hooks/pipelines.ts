import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import { projectApi, projectKey, useProjectId } from "../project";
import type {
  ModelDetail,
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
import { hubKeys } from "./hub";

const ACTIVE: ReadonlySet<RunStatus> = new Set(["queued", "running"]);

export function isActive(status: RunStatus): boolean {
  return ACTIVE.has(status);
}

export const pipelineKeys = {
  list: (project: string) => projectKey(project, "pipelines"),
  detail: (project: string, name: string) => projectKey(project, "pipelines", name),
  runsAll: (project: string) => projectKey(project, "runs"),
  runs: (project: string, query: RunsQuery) => projectKey(project, "runs", query),
  run: (project: string, id: string) => projectKey(project, "run", id),
  models: (project: string) => projectKey(project, "models"),
  model: (project: string, schema: string, name: string) => projectKey(project, "models", schema, name),
};

export function usePipelines() {
  const project = useProjectId();
  return useQuery({
    queryKey: pipelineKeys.list(project),
    queryFn: ({ signal }) => api<PipelineSummary[]>(projectApi(project, "/pipelines"), { signal }),
    refetchInterval: (query) =>
      query.state.data?.some((p) => p.last_run && isActive(p.last_run.status)) ? 2000 : 30_000,
  });
}

export function usePipeline(name: string | undefined) {
  const project = useProjectId();
  return useQuery({
    queryKey: pipelineKeys.detail(project, name ?? ""),
    queryFn: ({ signal }) =>
      api<PipelineDetail>(projectApi(project, `/pipelines/${encodeURIComponent(name ?? "")}`), { signal }),
    enabled: Boolean(name),
  });
}

export function useRuns(query: RunsQuery = {}) {
  const project = useProjectId();
  return useQuery({
    queryKey: pipelineKeys.runs(project, query),
    queryFn: ({ signal }) =>
      api<RunSummary[]>(projectApi(project, "/runs"), {
        query: { pipeline: query.pipeline, status: query.status, limit: query.limit },
        signal,
      }),
    // poll quickly while something is running, slowly otherwise
    refetchInterval: (q) => (q.state.data?.some((r) => isActive(r.status)) ? 2000 : 15_000),
  });
}

export function useRun(id: string | undefined) {
  const project = useProjectId();
  return useQuery({
    queryKey: pipelineKeys.run(project, id ?? ""),
    queryFn: ({ signal }) =>
      api<RunDetail>(projectApi(project, `/runs/${encodeURIComponent(id ?? "")}`), { signal }),
    enabled: Boolean(id),
    refetchInterval: (q) => (q.state.data && isActive(q.state.data.status) ? 1500 : false),
  });
}

export function useModels() {
  const project = useProjectId();
  return useQuery({
    queryKey: pipelineKeys.models(project),
    queryFn: ({ signal }) => api<ModelSummary[]>(projectApi(project, "/models"), { signal }),
  });
}

/** One model with its raw SQL, compiled SQL and compile error. */
export function useModel(schema: string | undefined, name: string | undefined) {
  const project = useProjectId();
  return useQuery({
    queryKey: pipelineKeys.model(project, schema ?? "", name ?? ""),
    queryFn: ({ signal }) =>
      api<ModelDetail>(
        projectApi(project, `/models/${encodeURIComponent(schema ?? "")}/${encodeURIComponent(name ?? "")}`),
        { signal },
      ),
    enabled: Boolean(schema && name),
  });
}

export function useRunPipeline() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, request }: { name: string; request?: RunPipelineRequest }) =>
      api<RunAccepted>(projectApi(project, `/pipelines/${encodeURIComponent(name)}:run`), {
        method: "POST",
        body: request ?? {},
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: pipelineKeys.runsAll(project) });
      void client.invalidateQueries({ queryKey: pipelineKeys.list(project) });
    },
  });
}

/** A pipeline spec as written to `pipelines/<name>.yml`. */
export type PipelineSpecInput = Record<string, unknown>;

/** Create or replace a pipeline from a spec (`PUT /pipelines/{name}`). */
export function useSavePipeline() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, spec }: { name: string; spec: PipelineSpecInput }) =>
      api<PipelineDetail>(projectApi(project, `/pipelines/${encodeURIComponent(name)}`), {
        method: "PUT",
        body: { spec },
      }),
    onSuccess: (detail) => {
      client.setQueryData(pipelineKeys.detail(project, detail.name), detail);
      void client.invalidateQueries({ queryKey: pipelineKeys.list(project) });
      void client.invalidateQueries({ queryKey: hubKeys.project(project) });
    },
  });
}

export function useDeletePipeline() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: string) =>
      api<void>(projectApi(project, `/pipelines/${encodeURIComponent(name)}`), { method: "DELETE" }),
    onSuccess: (_, name) => {
      client.removeQueries({ queryKey: pipelineKeys.detail(project, name) });
      void client.invalidateQueries({ queryKey: pipelineKeys.list(project) });
      void client.invalidateQueries({ queryKey: hubKeys.project(project) });
    },
  });
}
