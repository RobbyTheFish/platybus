/**
 * Server-sent events over `fetch` (the assistant streams a POST, which `EventSource`
 * cannot send). Implements the parts of the SSE format the server uses: `event:`, `data:`
 * (several lines join with "\n"), `id:`/`retry:` ignored, `:` comments, any line ending.
 */

export interface SseEvent {
  /** `message` when the event has no `event:` line. */
  event: string;
  data: string;
}

export interface SseParser {
  /** Feed the next decoded chunk; events complete in it are dispatched. */
  push(chunk: string): void;
  /** The stream ended: dispatch a last event without its trailing blank line. */
  end(): void;
}

export function createSseParser(onEvent: (event: SseEvent) => void): SseParser {
  let buffer = "";
  let name = "";
  let data: string[] = [];
  let hasData = false;

  const dispatch = () => {
    if (hasData) onEvent({ event: name || "message", data: data.join("\n") });
    name = "";
    data = [];
    hasData = false;
  };

  const line = (text: string) => {
    if (text === "") {
      dispatch();
      return;
    }
    if (text.startsWith(":")) return;
    const colon = text.indexOf(":");
    const field = colon === -1 ? text : text.slice(0, colon);
    let value = colon === -1 ? "" : text.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") name = value;
    else if (field === "data") {
      data.push(value);
      hasData = true;
    }
  };

  const drain = (final: boolean) => {
    for (;;) {
      const match = /\r\n|\r|\n/.exec(buffer);
      if (!match) break;
      // a lone "\r" at the end of a chunk may be the first half of "\r\n"
      if (match[0] === "\r" && match.index === buffer.length - 1 && !final) break;
      line(buffer.slice(0, match.index));
      buffer = buffer.slice(match.index + match[0].length);
    }
  };

  return {
    push(chunk) {
      buffer += chunk;
      drain(false);
    },
    end() {
      drain(true);
      if (buffer !== "") line(buffer);
      buffer = "";
      dispatch();
    },
  };
}

/** Read an SSE response body to its end, dispatching each event. */
export async function readSse(response: Response, onEvent: (event: SseEvent) => void): Promise<void> {
  const parser = createSseParser(onEvent);
  if (!response.body) {
    parser.push(await response.text());
    parser.end();
    return;
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      parser.push(decoder.decode(value, { stream: true }));
    }
    parser.push(decoder.decode());
    parser.end();
  } finally {
    reader.releaseLock();
  }
}
