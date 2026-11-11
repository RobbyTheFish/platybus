/**
 * Types for the connections API, aliased from the generated OpenAPI schema
 * (`npm run gen:api`).
 */
import type { components } from "./schema";

type S = components["schemas"];

export type ConnectionSummary = S["ConnectionModel"];
export type ConnectionTestResult = S["ConnectionCheckModel"];
export type ConnectionObjects = S["ConnectionObjectsModel"];
export type ConnectionCreate = S["ConnectionCreate"];
export type ConnectionCreated = S["ConnectionCreated"];

/** A connector offered by an installed plugin, with its "add connection" form. */
export type Connector = S["ConnectorModel"] & {
  /** Preset for the local sandbox (servers with the sandbox runner). */
  sandbox?: S["SandboxPresetModel"] | null;
};
export type ConnectorField = S["FormFieldModel"];
export type ConnectorFieldKind = ConnectorField["kind"];

/** Values typed into a connector form (sent as `values`). */
export type ConnectorValues = Record<string, string | boolean>;
