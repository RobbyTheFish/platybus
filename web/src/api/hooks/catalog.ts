import { useQueries, useQuery } from "@tanstack/react-query";

import { api } from "../client";
import { projectApi, projectKey, useProjectId } from "../project";
import type { SchemaInfo, Snapshot, TableDetail, TableInfo } from "../types";

/** `store` is the store name, or undefined for the project's primary store. */
export const catalogKeys = {
  all: (project: string) => projectKey(project, "catalog"),
  schemas: (project: string, store?: string) => projectKey(project, "catalog", store ?? "", "schemas"),
  tables: (project: string, store?: string, schema?: string) =>
    projectKey(project, "catalog", store ?? "", "tables", schema ?? "*"),
  table: (project: string, store: string | undefined, schema: string, table: string) =>
    projectKey(project, "catalog", store ?? "", "table", schema, table),
  snapshots: (project: string, store?: string, table?: string) =>
    projectKey(project, "catalog", store ?? "", "snapshots", table ?? "*"),
};

export function useSchemas(store?: string, enabled = true) {
  const project = useProjectId();
  return useQuery({
    queryKey: catalogKeys.schemas(project, store),
    queryFn: ({ signal }) =>
      api<SchemaInfo[]>(projectApi(project, "/catalog/schemas"), { query: { store }, signal }),
    enabled,
  });
}

export function useTables(schema?: string, enabled = true, store?: string) {
  const project = useProjectId();
  return useQuery({
    queryKey: catalogKeys.tables(project, store, schema),
    queryFn: ({ signal }) =>
      api<TableInfo[]>(projectApi(project, "/catalog/tables"), { query: { schema, store }, signal }),
    enabled,
  });
}

function fetchTable(project: string, store: string | undefined, schema: string, table: string, signal?: AbortSignal) {
  return api<TableDetail>(
    projectApi(project, `/catalog/tables/${encodeURIComponent(schema)}/${encodeURIComponent(table)}`),
    { query: { store }, signal },
  );
}

export function useTableDetail(schema: string | undefined, table: string | undefined, store?: string) {
  const project = useProjectId();
  return useQuery({
    queryKey: catalogKeys.table(project, store, schema ?? "", table ?? ""),
    queryFn: ({ signal }) => fetchTable(project, store, schema ?? "", table ?? "", signal),
    enabled: Boolean(schema && table),
  });
}

export function useSnapshots(table?: string, store?: string, enabled = true, limit = 50) {
  const project = useProjectId();
  return useQuery({
    queryKey: [...catalogKeys.snapshots(project, store, table), limit],
    queryFn: ({ signal }) =>
      api<Snapshot[]>(projectApi(project, "/catalog/snapshots"), { query: { table, limit, store }, signal }),
    enabled,
  });
}

/** Maximum number of tables whose columns are loaded for SQL autocompletion. */
const COMPLETION_TABLE_LIMIT = 200;

/** Every table of a store with its columns (for SQL autocompletion). */
export function useCatalogColumns(store?: string): TableDetail[] {
  const project = useProjectId();
  const tables = useTables(undefined, true, store);
  const list = (tables.data ?? []).slice(0, COMPLETION_TABLE_LIMIT);
  const details = useQueries({
    queries: list.map((t) => ({
      queryKey: catalogKeys.table(project, store, t.schema, t.name),
      queryFn: ({ signal }: { signal: AbortSignal }) => fetchTable(project, store, t.schema, t.name, signal),
      staleTime: 60_000,
    })),
  });
  return details.flatMap((d) => (d.data ? [d.data] : []));
}
