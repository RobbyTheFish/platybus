import { api, apiBlob } from "../client";
import { projectApi } from "../project";
import type { CancelResponse, SqlRequest, SqlResponse } from "../types";

export type ExportFormat = "csv" | "parquet";

export function runSql(project: string, request: SqlRequest, signal?: AbortSignal): Promise<SqlResponse> {
  return api<SqlResponse>(projectApi(project, "/sql"), { body: request, signal });
}

export function cancelQuery(project: string, queryId: string): Promise<CancelResponse> {
  return api<CancelResponse>(projectApi(project, `/queries/${encodeURIComponent(queryId)}:cancel`), {
    method: "POST",
  });
}

export function exportSql(project: string, request: SqlRequest, format: ExportFormat): Promise<Blob> {
  return apiBlob(projectApi(project, "/sql"), { body: request, query: { format } });
}

/** New client-side query id (used to cancel the query). */
export function newQueryId(): string {
  const random =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return random.replace(/[^A-Za-z0-9_-]/g, "").slice(0, 32);
}
