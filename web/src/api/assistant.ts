/**
 * Types for the assistant API (`/api/assistant/...`, `/api/projects/{id}/assistant/...`):
 * LLM providers, the project's assistant config, conversations, streamed replies and the
 * MCP server description.
 *
 * Hand-written from the API contract: the endpoints are not in `openapi.json` yet.
 * Replace with aliases of the generated schema once they are.
 */
import type { JsonSchema, PluginSettings } from "./plugins";

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

/** An LLM provider offered by an installed plugin. */
export interface AssistantProvider {
  key: string;
  title: string;
  description: string;
  plugin: string;
  settings_schema: JsonSchema | null;
  models: string[];
  default_model: string | null;
  requires_key: boolean;
}

/** The project's assistant settings; secrets in `settings` arrive masked. */
export interface AssistantConfig {
  enabled: boolean;
  provider: string | null;
  model: string | null;
  settings: PluginSettings;
  allow_dashboard_writes: boolean;
  max_steps: number;
  row_limit: number;
  skills_enabled: string[];
  marketplace_url: string | null;
  configured: boolean;
  problems: string[];
}

/** Writable fields of `AssistantConfig` (`PUT .../assistant/config`). */
export type AssistantConfigUpdate = Pick<
  AssistantConfig,
  | "enabled"
  | "provider"
  | "model"
  | "settings"
  | "allow_dashboard_writes"
  | "max_steps"
  | "row_limit"
  | "skills_enabled"
  | "marketplace_url"
>;

/** A masked secret sent back unchanged means "keep the stored value". */
export const SECRET_PLACEHOLDER = "********";

export interface AssistantTestResult {
  ok: boolean;
  message: string;
  model: string | null;
}

export interface ConversationSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface TableToolData {
  kind: "table";
  columns: { name: string; type: string }[];
  rows: Json[][];
  row_count: number;
  truncated: boolean;
  sql: string;
}

export interface DashboardToolData {
  kind: "dashboard";
  name: string;
  title: string;
  path: string;
  /** UI route of the dashboard: `/p/{id}/dashboards/{name}`. */
  url: string;
}

export interface LogToolData {
  kind: "log";
  source: string;
  lines: string[];
}

export interface JsonToolData {
  kind: "json";
  value: Json;
}

export type ToolData = TableToolData | DashboardToolData | LogToolData | JsonToolData;

export interface TextBlock {
  type: "text";
  text: string;
}

export interface ToolCallBlock {
  type: "tool_call";
  id: string;
  name: string;
  input: Record<string, Json>;
}

export interface ToolResultBlock {
  type: "tool_result";
  tool_call_id: string;
  name: string;
  ok: boolean;
  summary: string;
  data: ToolData | null;
}

export type Block = TextBlock | ToolCallBlock | ToolResultBlock;

export interface Message {
  id: string;
  role: "user" | "assistant";
  created_at: string;
  content: Block[];
}

export interface Conversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  messages: Message[];
}

/** Events of `POST .../conversations/{cid}/messages` (`text/event-stream`). */
export type StreamEvent =
  | { event: "message"; data: { id: string; role: "user" } }
  | { event: "text"; data: { delta: string } }
  | { event: "tool_call"; data: Omit<ToolCallBlock, "type"> }
  | { event: "tool_result"; data: Omit<ToolResultBlock, "type"> }
  | {
      event: "done";
      data: {
        message_id: string;
        stop_reason: string | null;
        usage: { input_tokens: number; output_tokens: number } | null;
      };
    }
  | { event: "error"; data: { code: string; message: string } };

export type StreamEventName = StreamEvent["event"];

export interface McpTool {
  name: string;
  description: string;
  read_only: boolean;
}

export interface McpInfo {
  http_url: string;
  stdio: { command: string; args: string[] };
  tools: McpTool[];
  client_snippets: { claude_desktop: string; cursor: string };
}

/** Error code of a request made while the project has no usable assistant config. */
export const NOT_CONFIGURED = "assistant_not_configured";
