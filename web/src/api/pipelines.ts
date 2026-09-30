/**
 * Types for the pipelines / runs / models API, aliased from the generated OpenAPI schema
 * (`npm run gen:api`).
 */
import type { components } from "./schema";

type S = components["schemas"];

export type RunSummary = S["RunSummary"];
export type RunStep = S["RunStep"];
export type RunDetail = S["RunDetail"];
export type PipelineSummary = S["PipelineSummary"];
export type PipelineStepCounts = PipelineSummary["steps"];
export type PipelineDetail = S["PipelineDetail"];
export type ModelSummary = S["ModelSummary"];
export type RunPipelineRequest = S["RunRequest"];
export type RunAccepted = S["RunQueued"];

export type RunStatus = RunSummary["status"];
export type RunTrigger = RunSummary["trigger"];
export type StepKind = RunStep["kind"];
export type StepStatus = RunStep["status"];

export interface RunsQuery {
  pipeline?: string;
  status?: RunStatus;
  limit?: number;
}
