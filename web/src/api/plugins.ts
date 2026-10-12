/**
 * Types for the plugins / dashboard-providers API, aliased from the generated OpenAPI
 * schema (`npm run gen:api`).
 */
import type { components } from "./schema";

type S = components["schemas"];
type JsonValue = S["JsonValue"];

export type PluginInfo = S["PluginModel"];
export type PluginKind = NonNullable<PluginInfo["kind"]>;
export type PluginSelection = S["PluginSelection"];
export type DashboardProvider = S["DashboardProviderModel"];
export type DashboardEntry = S["DashboardEntryModel"];

/** Plugin settings as sent to / received from the server. */
export type PluginSettings = Record<string, JsonValue>;

/** The subset of JSON Schema that plugin settings use (Pydantic output). */
export interface JsonSchema {
  type?: string | string[];
  title?: string;
  description?: string;
  default?: JsonValue;
  enum?: JsonValue[];
  properties?: Record<string, JsonSchema>;
  required?: string[];
  items?: JsonSchema;
  anyOf?: JsonSchema[];
  $ref?: string;
  $defs?: Record<string, JsonSchema>;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
  format?: string;
}
