/** Shared API fixtures for page tests. */
import type { Connector, ProjectDetail, ProjectSummary, ServiceCatalog, Store, StoreType } from "../api/types";

export const ducklake: StoreType = {
  key: "ducklake",
  title: "DuckLake",
  category: "lakehouse",
  description: "Lakehouse tables with snapshots.",
  capabilities: { replace_table: true, views: true, merge: true, snapshots: true },
  settings_schema: {
    type: "object",
    properties: {
      storage: { anyOf: [{ type: "string" }, { type: "null" }], title: "Storage", description: "Where Parquet files go." },
      catalog: { anyOf: [{ type: "string" }, { type: "null" }], title: "Catalog" },
    },
  },
  transforms: null,
  zero_config: true,
  sandbox: null,
};

export const duckdb: StoreType = {
  key: "duckdb",
  title: "DuckDB",
  category: "warehouse",
  description: "A local warehouse file.",
  capabilities: { replace_table: true, views: true, merge: true, snapshots: false },
  settings_schema: {
    type: "object",
    properties: { path: { type: "string", title: "Path" }, read_only: { type: "boolean", title: "Read Only", default: false } },
  },
  transforms: ["sql"],
  zero_config: true,
  sandbox: null,
};

export const fileConnector: Connector = {
  key: "file",
  plugin: "files",
  title: "Local files",
  description: "A folder on the server's disk.",
  schemes: ["file"],
  strategy: "attach",
  fields: [
    { name: "path", label: "Path", kind: "text", required: true, default: null, placeholder: null, help: null, options: [], secret: false },
  ],
};

export const catalog: ServiceCatalog = {
  stores: [ducklake, duckdb],
  transforms: [
    { name: "dbt", title: "dbt", description: "dbt-core models." },
    { name: "sql", title: "SQL models", description: "Built-in SQL models." },
  ],
  connectors: [fileConnector],
  dashboards: [],
  datasets: [
    {
      key: "shop",
      title: "Shop",
      description: "Orders and customers.",
      size: "small",
      default_schema: "shop",
      tables: [{ name: "orders", description: "" }],
      options_schema: {
        type: "object",
        properties: { rows: { type: "integer", title: "Rows", minimum: 1, description: "Rows per table." } },
      },
    },
  ],
  templates: [
    { key: "empty", title: "Empty project", description: "Only the skeleton." },
    { key: "demo", title: "Demo pipeline", description: "A runnable pipeline." },
  ],
  examples: [],
};

export function store(overrides: Partial<Store> = {}): Store {
  return {
    name: "lake",
    type: "ducklake",
    title: "DuckLake",
    category: "lakehouse",
    primary: true,
    status: "ready",
    error: null,
    capabilities: ducklake.capabilities,
    info: { location: "file:///data/" },
    settings: {},
    ...overrides,
  };
}

export function summary(overrides: Partial<ProjectSummary> = {}): ProjectSummary {
  return {
    id: "test",
    title: "Test project",
    description: null,
    labels: {},
    path: "/hub/projects/test",
    external: false,
    status: "ready",
    error: null,
    store: { name: "lake", type: "ducklake" },
    transform: "dbt",
    ...overrides,
  };
}

export function detail(overrides: Partial<ProjectDetail> = {}): ProjectDetail {
  return {
    ...summary(),
    stores: [store()],
    counts: { sources: 0, pipelines: 0, models: 0, stores: 1 },
    ...overrides,
  };
}
