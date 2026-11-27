import { describe, expect, it } from "vitest";

import { createSseParser, readSse, type SseEvent } from "./sse";

function parse(chunks: string[]): SseEvent[] {
  const events: SseEvent[] = [];
  const parser = createSseParser((e) => events.push(e));
  for (const chunk of chunks) parser.push(chunk);
  parser.end();
  return events;
}

/** A streamed response whose body arrives in exactly these byte chunks. */
function streamOf(chunks: Uint8Array[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk);
      controller.close();
    },
  });
  return new Response(body, { headers: { "content-type": "text/event-stream" } });
}

describe("SSE parser", () => {
  it("parses several events in one chunk", () => {
    const events = parse(['event: text\ndata: {"delta":"Hel"}\n\nevent: text\ndata: {"delta":"lo"}\n\nevent: done\ndata: {}\n\n']);
    expect(events).toEqual([
      { event: "text", data: '{"delta":"Hel"}' },
      { event: "text", data: '{"delta":"lo"}' },
      { event: "done", data: "{}" },
    ]);
  });

  it("joins events split at any chunk boundary", () => {
    const text = 'event: tool_call\ndata: {"id":"t1","name":"run_sql"}\n\nevent: text\ndata: {"delta":"ok"}\n\n';
    const whole = parse([text]);
    for (let cut = 1; cut < text.length; cut += 1) {
      expect(parse([text.slice(0, cut), text.slice(cut)])).toEqual(whole);
    }
    // one character at a time
    expect(parse(text.split(""))).toEqual(whole);
  });

  it("handles CRLF and CR line endings, also split between \\r and \\n", () => {
    expect(parse(["event: text\r", "\ndata: a\r\n\r", "\n"])).toEqual([{ event: "text", data: "a" }]);
    expect(parse(["event: text\rdata: b\r\r"])).toEqual([{ event: "text", data: "b" }]);
  });

  it("joins multi-line data, ignores comments and unknown fields, defaults the event name", () => {
    expect(parse([": keep-alive\n\nid: 7\nretry: 100\ndata: line 1\ndata: line 2\n\n"])).toEqual([
      { event: "message", data: "line 1\nline 2" },
    ]);
  });

  it("dispatches a last event without its blank line at the end of the stream", () => {
    expect(parse(['event: error\ndata: {"code":"llm_error","message":"rate limited"}'])).toEqual([
      { event: "error", data: '{"code":"llm_error","message":"rate limited"}' },
    ]);
  });

  it("does not emit an event without data", () => {
    expect(parse(["event: text\n\n"])).toEqual([]);
  });

  it("reads a response body, decoding UTF-8 split across chunks", async () => {
    const bytes = new TextEncoder().encode('event: text\ndata: {"delta":"Привет"}\n\nevent: error\ndata: {"code":"x","message":"boom"}\n\n');
    // cut inside the two-byte "П"
    const cut = bytes.indexOf(0xd0) + 1;
    const events: SseEvent[] = [];
    await readSse(streamOf([bytes.slice(0, cut), bytes.slice(cut)]), (e) => events.push(e));
    expect(events.map((e) => [e.event, JSON.parse(e.data) as unknown])).toEqual([
      ["text", { delta: "Привет" }],
      ["error", { code: "x", message: "boom" }],
    ]);
  });
});
