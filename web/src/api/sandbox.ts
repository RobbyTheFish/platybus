/**
 * Types for the sandbox API (`/api/sandbox`): local containers that emulate storage and
 * source systems, plus on-demand BI tools. Aliased from the generated OpenAPI schema
 * (`npm run gen:api`).
 */
import type { components } from "./schema";

type S = components["schemas"];

export type SandboxStatus = S["SandboxStatusModel"];
export type SandboxState = SandboxStatus["state"];
export type SandboxService = S["SandboxServiceModel"];
export type SandboxServiceState = SandboxService["state"];
export type SandboxServiceKind = SandboxService["kind"];
export type SandboxLogs = S["SandboxLogsModel"];
