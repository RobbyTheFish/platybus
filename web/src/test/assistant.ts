/** Fixtures for the assistant tests: config, providers and streamed (SSE) responses. */
import type { AssistantConfig, AssistantProvider, ConversationSummary, Message } from "../api/assistant";

export function assistantConfig(over: Partial<AssistantConfig> = {}): AssistantConfig {
  return {
    enabled: true,
    provider: "anthropic",
    model: "claude-sonnet-5-5",
    settings: { api_key: "********" },
    allow_dashboard_writes: false,
    max_steps: 12,
    row_limit: 200,
    skills_enabled: ["sql-analyst"],
    marketplace_url: null,
    configured: true,
    problems: [],
    ...over,
  };
}

export function provider(over: Partial<AssistantProvider> & Pick<AssistantProvider, "key">): AssistantProvider {
  return {
    title: over.key,
    description: `${over.key} provider`,
    plugin: "platybus-assistant",
    settings_schema: null,
    models: [],
    default_model: null,
    requires_key: false,
    ...over,
  };
}

export function summary(id: string, title: string, over: Partial<ConversationSummary> = {}): ConversationSummary {
  return {
    id,
    title,
    created_at: "2026-11-01T10:00:00Z",
    updated_at: "2026-11-01T10:05:00Z",
    message_count: 2,
    ...over,
  };
}

export function userMessage(id: string, text: string): Message {
  return { id, role: "user", created_at: "2026-11-01T10:00:00Z", content: [{ type: "text", text }] };
}

export function assistantMessage(id: string, content: Message["content"]): Message {
  return { id, role: "assistant", created_at: "2026-11-01T10:00:01Z", content };
}

export type SseItem = [event: string, data: unknown];

const encoder = new TextEncoder();

function frame([event, data]: SseItem): Uint8Array {
  return encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
}

/** A complete `text/event-stream` response; each event arrives as its own chunk. */
export function sseResponse(items: SseItem[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const item of items) controller.enqueue(frame(item));
      controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
}

/**
 * A stream the test feeds event by event; it fails with an AbortError when the request's
 * signal fires (as `fetch` does).
 */
export function controlledStream(signal?: AbortSignal) {
  let controller: ReadableStreamDefaultController<Uint8Array> | null = null;
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c;
    },
  });
  signal?.addEventListener("abort", () => {
    controller?.error(new DOMException("The operation was aborted.", "AbortError"));
  });
  return {
    response: new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } }),
    send: (event: string, data: unknown) => controller?.enqueue(frame([event, data])),
    close: () => controller?.close(),
  };
}
