/**
 * Types for the connections API, aliased from the generated OpenAPI schema
 * (`npm run gen:api`).
 */
import type { components } from "./schema";

type S = components["schemas"];

export type ConnectionSummary = S["ConnectionModel"];
export type ConnectionTestResult = S["ConnectionCheckModel"];
export type ConnectionObjects = S["ConnectionObjectsModel"];
