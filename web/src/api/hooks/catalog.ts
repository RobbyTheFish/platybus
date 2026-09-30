import { useQueries, useQuery } from "@tanstack/react-query";

import { api } from "../client";
import type { Health, SchemaInfo, Snapshot, TableDetail, TableInfo } from "../types";

export const catalogKeys = {
  health: ["health"] as const,
  schemas: ["catalog", "schemas"] as const,
  tables: (schema?: string) => ["catalog", "tables", schema ?? "*"] as const,
  table: (schema: string, table: string) => ["catalog", "table", schema, table] as const,
  snapshots: (table?: string) => ["catalog", "snapshots", table ?? "*"] as const,
};

export function useHealth() {
  return useQuery({
    queryKey: catalogKeys.health,
    queryFn: ({ signal }) => api<Health>("/api/health", { signal }),
    staleTime: 60_000,
  });
}

export function useSchemas() {
  return useQuery({
    queryKey: catalogKeys.schemas,
    queryFn: ({ signal }) => api<SchemaInfo[]>("/api/catalog/schemas", { signal }),
  });
}

export function useTables(schema?: string, enabled = true) {
  return useQuery({
    queryKey: catalogKeys.tables(schema),
    queryFn: ({ signal }) =>
      api<TableInfo[]>("/api/catalog/tables", { query: { schema }, signal }),
    enabled,
  });
}

function fetchTable(schema: string, table: string, signal?: AbortSignal) {
  return api<TableDetail>(
    `/api/catalog/tables/${encodeURIComponent(schema)}/${encodeURIComponent(table)}`,
    { signal },
  );
}

export function useTableDetail(schema: string | undefined, table: string | undefined) {
  return useQuery({
    queryKey: catalogKeys.table(schema ?? "", table ?? ""),
    queryFn: ({ signal }) => fetchTable(schema ?? "", table ?? "", signal),
    enabled: Boolean(schema && table),
  });
}

export function useSnapshots(table?: string, limit = 50) {
  return useQuery({
    queryKey: [...catalogKeys.snapshots(table), limit],
    queryFn: ({ signal }) =>
      api<Snapshot[]>("/api/catalog/snapshots", { query: { table, limit }, signal }),
  });
}

/** Maximum number of tables whose columns are loaded for SQL autocompletion. */
const COMPLETION_TABLE_LIMIT = 200;

/** Every table with its columns (for SQL autocompletion). */
export function useCatalogColumns(): TableDetail[] {
  const tables = useTables();
  const list = (tables.data ?? []).slice(0, COMPLETION_TABLE_LIMIT);
  const details = useQueries({
    queries: list.map((t) => ({
      queryKey: catalogKeys.table(t.schema, t.name),
      queryFn: ({ signal }: { signal: AbortSignal }) => fetchTable(t.schema, t.name, signal),
      staleTime: 60_000,
    })),
  });
  return details.flatMap((d) => (d.data ? [d.data] : []));
}
