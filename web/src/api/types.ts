/**
 * Friendly aliases over the generated OpenAPI types (`schema.d.ts`, `npm run gen:api`).
 * Pipelines/runs/models (M4) and connections (M3) are hand-written in `pipelines.ts`
 * and `connections.ts` until their routers are merged and the schema is regenerated.
 */
import type { components } from "./schema";

type S = components["schemas"];

export type Health = S["HealthResponse"];
export type JsonScalar = S["JsonScalar"];
export type JsonValue = S["JsonValue"];
export type ColumnInfo = S["ColumnModel"];

export type SqlRequest = S["SqlRequest"];
export type SqlResponse = S["SqlResponse"];
export type CancelResponse = S["CancelResponse"];

export type SchemaInfo = S["SchemaModel"];
export type TableInfo = S["TableModel"];
export type TableDetail = S["TableDetail"];
export type TableColumn = S["ColumnInfoModel"];
export type Snapshot = S["SnapshotModel"];

export type DashboardSummary = S["DashboardSummaryModel"];
export type DashboardDetail = S["DashboardDetail"];
export type DashboardWidget = S["DashboardWidgetModel"];
export type WidgetSpec = DashboardWidget["spec"];
export type WidgetType = WidgetSpec["type"];
export type FilterSpec = S["FilterSpec"];
export type DateRange = S["DateRange"];
export type FilterInput = S["FilterInput"];
export type WidgetQueryRequest = S["WidgetQueryRequest"];
export type WidgetQueryResponse = S["WidgetQueryResponse"];
export type FilterOptions = S["FilterOptionsResponse"];

export type KpiSpec = S["KpiWidget"];
export type LineSpec = S["LineWidget"];
export type BarSpec = S["BarWidget"];
export type AreaSpec = S["AreaWidget"];
export type PieSpec = S["PieWidget"];
export type TableSpec = S["TableWidget"];
export type MarkdownSpec = S["MarkdownWidget"];

/** Tabular result shared by `/api/sql` and widget queries. */
export interface TabularResult {
  columns: ColumnInfo[];
  rows: JsonValue[][];
}

export * from "./pipelines";
export * from "./connections";
