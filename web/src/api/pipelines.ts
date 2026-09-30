/**
 * Hand-written types for the pipelines / runs / models API (milestone M4).
 * Replace with generated aliases once the M4 routers are in `openapi.json`.
 */

export type RunStatus = "queued" | "running" | "success" | "failed";
export type RunTrigger = "manual" | "schedule" | "api" | "cli";
export type StepKind = "seed" | "extract" | "model" | "check";
export type StepStatus = "success" | "failed" | "skipped" | "warn";

export interface RunSummary {
  run_id: string;
  pipeline: string;
  trigger: RunTrigger;
  status: RunStatus;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  error: string | null;
}

export interface RunStep {
  name: string;
  kind: StepKind;
  status: StepStatus;
  rows: number | null;
  duration_ms: number;
  message: string | null;
}

export interface RunDetail extends RunSummary {
  steps: RunStep[];
  log: string;
}

export interface PipelineStepCounts {
  seeds: number;
  extract: number;
  models: number;
  checks: number;
}

export interface PipelineSummary {
  name: string;
  description: string | null;
  schedule: string | null;
  next_run_at: string | null;
  last_run: RunSummary | null;
  steps: PipelineStepCounts;
}

export interface ModelSummary {
  name: string;
  schema: string;
  materialized: string;
  depends_on: string[];
  path: string;
  tags: string[];
}

export interface PipelineDetail extends PipelineSummary {
  spec: Record<string, unknown>;
  models: ModelSummary[];
}

export interface RunPipelineRequest {
  select?: string[];
  full_refresh?: boolean;
}

export interface RunAccepted {
  run_id: string;
  pipeline: string;
  status: "queued";
}

export interface RunsQuery {
  pipeline?: string;
  status?: RunStatus;
  limit?: number;
}
