/**
 * Hand-written types for the connections API (milestone M3).
 * Replace with generated aliases once the M3 router is in `openapi.json`.
 */

export interface ConnectionSummary {
  name: string;
  scheme: string;
  /** URL with secrets masked by the server. */
  url: string;
  description: string | null;
}

export interface ConnectionTestResult {
  ok: boolean;
  message: string;
  latency_ms: number;
  details: Record<string, unknown>;
}
