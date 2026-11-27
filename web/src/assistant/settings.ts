import { SECRET_PLACEHOLDER } from "../api/assistant";
import type { PluginSettings } from "../api/types";
import { MASK, toSettings, type Draft, type SchemaField } from "../plugins/schema";

/**
 * Provider settings to send: an untouched stored secret goes back as the API's masked
 * placeholder, which means "keep"; the value itself never reaches the browser.
 */
export function assistantSettings(fields: SchemaField[], draft: Draft, stored: PluginSettings): PluginSettings {
  const out = toSettings(fields, draft, stored);
  for (const field of fields) {
    if (field.kind === "secret" && out[field.name] === MASK) out[field.name] = SECRET_PLACEHOLDER;
  }
  return out;
}

/** The draft without typed secrets (after they were saved). */
export function clearSecrets(fields: SchemaField[], draft: Draft): Draft {
  const out = { ...draft };
  for (const field of fields) if (field.kind === "secret") out[field.name] = "";
  return out;
}
