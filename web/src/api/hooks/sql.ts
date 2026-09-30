import { useMutation } from "@tanstack/react-query";

import { api, apiBlob } from "../client";
import type { CancelResponse, SqlRequest, SqlResponse } from "../types";

export type ExportFormat = "csv" | "parquet";

export function runSql(request: SqlRequest, signal?: AbortSignal): Promise<SqlResponse> {
  return api<SqlResponse>("/api/sql", { body: request, signal });
}

export function cancelQuery(queryId: string): Promise<CancelResponse> {
  return api<CancelResponse>(`/api/queries/${encodeURIComponent(queryId)}:cancel`, {
    method: "POST",
  });
}

export function exportSql(request: SqlRequest, format: ExportFormat): Promise<Blob> {
  return apiBlob("/api/sql", { body: request, query: { format } });
}

/** New client-side query id (used to cancel the query). */
export function newQueryId(): string {
  const random =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return random.replace(/[^A-Za-z0-9_-]/g, "").slice(0, 32);
}

export function useRunSql() {
  return useMutation({ mutationFn: (request: SqlRequest) => runSql(request) });
}
