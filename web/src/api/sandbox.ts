/**
 * Types for the sandbox API (`/api/sandbox`): local containers that emulate storage and
 * source systems.
 *
 * Hand-written from the API contract: the endpoints are not in `openapi.json` of every
 * build yet. Replace with aliases of the generated schema once they are.
 */

export type SandboxState = "stopped" | "starting" | "running" | "partial" | "error";
export type SandboxServiceState = "running" | "starting" | "exited" | "missing";
export type SandboxServiceKind = "storage" | "catalog" | "warehouse" | "source";

export interface SandboxService {
  name: string;
  title: string;
  kind: SandboxServiceKind;
  description: string;
  image: string;
  plugin: string | null;
  state: SandboxServiceState;
  healthy: boolean;
  ports: number[];
  endpoints: Record<string, string>;
  depends_on: string[];
}

export interface SandboxStatus {
  available: boolean;
  reason: string | null;
  state: SandboxState;
  error: string | null;
  services: SandboxService[];
}

export interface SandboxLogs {
  service: string;
  lines: string[];
}
