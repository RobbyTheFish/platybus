/**
 * Types for the hub API (projects, the service catalog, stores, files, sample datasets),
 * aliased from the generated OpenAPI schema (`npm run gen:api`).
 */
import type { Connector } from "./connections";
import type { components } from "./schema";

type S = components["schemas"];

export type HubInfo = S["HubInfo"];
export type ProjectSummary = S["ProjectSummary"];
export type ProjectDetail = S["ProjectDetail"];
export type ProjectStatus = ProjectSummary["status"];
export type ProjectCreate = S["ProjectCreate"];
export type ProjectCreated = S["ProjectCreated"];
export type ProjectUpdate = S["ProjectUpdate"];
export type ProjectStoreCreate = S["ProjectStoreCreate"];
export type ProjectSourceCreate = S["ProjectSourceCreate"];

/** The service catalog; connectors may carry a sandbox preset on servers with the sandbox. */
export type ServiceCatalog = Omit<S["ServiceCatalog"], "connectors"> & { connectors: Connector[] };
export type StoreType = S["StoreTypeModel"];
export type StoreCategory = StoreType["category"];
export type StoreCapabilities = S["StoreCapabilitiesModel"];
export type SandboxPreset = S["SandboxPresetModel"];
export type TransformType = S["TransformTypeModel"];
export type DashboardType = S["DashboardTypeModel"];
export type Dataset = S["DatasetModel"];
export type DatasetLoadRequest = S["DatasetLoadRequest"];
export type DatasetResult = S["DatasetResultModel"];
export type ProjectTemplate = S["TemplateModel"];

export type Store = S["StoreModel"];
export type StoreCreate = S["StoreCreate"];
export type StoreCheck = S["StoreCheckModel"];

export type FileEntry = S["FileEntryModel"];
export type FileContent = S["FileContentModel"];
export type FileWrite = S["FileWrite"];

export type ModelDetail = S["ModelDetail"];
export type PipelineWrite = S["PipelineWrite"];
