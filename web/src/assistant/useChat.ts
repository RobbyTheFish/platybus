import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  NOT_CONFIGURED,
  type Block,
  type ConversationSummary,
  type Message,
  type StreamEvent,
} from "../api/assistant";
import { api, isApiError } from "../api/client";
import { assistantKeys, postMessage } from "../api/hooks/assistant";
import { projectApi, useProjectId } from "../api/project";
import { errorMessage } from "../lib/errors";
import { readSse } from "./sse";

/** The exchange being streamed right now (or the last one, when it failed before being stored). */
export interface Turn {
  conversation: string | null;
  user: Message;
  assistant: Block[];
  /** Ids of the stored messages shown above the turn: newer stored ones are this turn. */
  baseIds: string[];
  /** The server stored the user message (`message` event). */
  stored: boolean;
  streaming: boolean;
}

export interface ChatNotice {
  conversation: string | null;
  kind: "stopped" | "error";
  message: string;
}

/** Title of a new conversation: the first line of the first message, shortened. */
export function titleFrom(content: string): string {
  const line = content.trim().split(/\r?\n/)[0] ?? "";
  return line.length > 60 ? `${line.slice(0, 57).trimEnd()}…` : line;
}

/** Apply one stream event to the assistant blocks of a turn. */
export function applyEvent(blocks: Block[], event: StreamEvent): Block[] {
  switch (event.event) {
    case "text": {
      const last = blocks[blocks.length - 1];
      if (last?.type === "text") return [...blocks.slice(0, -1), { type: "text", text: last.text + event.data.delta }];
      return [...blocks, { type: "text", text: event.data.delta }];
    }
    case "tool_call":
      return [...blocks, { type: "tool_call", ...event.data }];
    case "tool_result":
      return [...blocks, { type: "tool_result", ...event.data }];
    default:
      return blocks;
  }
}

function parseEvent(event: string, data: string): StreamEvent | null {
  try {
    return { event, data: JSON.parse(data) as unknown } as StreamEvent;
  } catch {
    return null;
  }
}

/**
 * Sending a message and streaming the reply of one conversation. Without a conversation,
 * the first message creates one (`onCreated` gets its id, e.g. to put it in the address).
 */
export function useChat({
  conversation,
  storedIds,
  onCreated,
}: {
  conversation: string | null;
  /** Ids of the conversation's stored messages right now. */
  storedIds: string[];
  onCreated: (id: string) => void;
}) {
  const project = useProjectId();
  const client = useQueryClient();
  const [turn, setTurn] = useState<Turn | null>(null);
  const [notice, setNotice] = useState<ChatNotice | null>(null);
  const [notConfigured, setNotConfigured] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const turnConversation = useRef<string | null>(null);
  const storedRef = useRef(storedIds);
  storedRef.current = storedIds;
  const onCreatedRef = useRef(onCreated);
  onCreatedRef.current = onCreated;

  // another conversation was opened: drop what belongs to the previous one
  useEffect(() => {
    if (turnConversation.current !== conversation) {
      abortRef.current?.abort();
      abortRef.current = null;
      turnConversation.current = conversation;
      setTurn(null);
      setNotice(null);
    }
  }, [conversation]);

  useEffect(() => () => abortRef.current?.abort(), []);

  const stop = useCallback(() => abortRef.current?.abort(), []);

  const send = useCallback(
    async (content: string) => {
      const text = content.trim();
      if (!text || abortRef.current) return;
      const controller = new AbortController();
      abortRef.current = controller;
      setNotice(null);
      let cid = conversation;
      let stored = false;
      setTurn({
        conversation: cid,
        user: {
          id: "pending",
          role: "user",
          created_at: new Date().toISOString(),
          content: [{ type: "text", text }],
        },
        assistant: [],
        baseIds: storedRef.current,
        stored: false,
        streaming: true,
      });
      const update = (fn: (t: Turn) => Turn) => {
        if (!controller.signal.aborted) setTurn((t) => (t ? fn(t) : t));
      };
      try {
        if (!cid) {
          const created = await api<ConversationSummary>(projectApi(project, "/assistant/conversations"), {
            method: "POST",
            body: { title: titleFrom(text) },
            signal: controller.signal,
          });
          cid = created.id;
          turnConversation.current = cid;
          update((t) => ({ ...t, conversation: cid }));
          void client.invalidateQueries({ queryKey: assistantKeys.conversations(project) });
          onCreatedRef.current(cid);
        }
        const response = await postMessage(project, cid, text, controller.signal);
        let failure: string | null = null;
        await readSse(response, ({ event, data }) => {
          const parsed = parseEvent(event, data);
          if (!parsed) return;
          if (parsed.event === "message") {
            stored = true;
            update((t) => ({ ...t, stored: true, user: { ...t.user, id: parsed.data.id } }));
          } else if (parsed.event === "error") {
            failure = parsed.data.message || parsed.data.code;
            if (parsed.data.code === NOT_CONFIGURED) setNotConfigured(true);
          } else {
            update((t) => ({ ...t, assistant: applyEvent(t.assistant, parsed) }));
          }
        });
        if (failure !== null) setNotice({ conversation: cid, kind: "error", message: failure });
      } catch (err) {
        if (controller.signal.aborted || (err instanceof DOMException && err.name === "AbortError")) {
          if (turnConversation.current === cid) setNotice({ conversation: cid, kind: "stopped", message: "Stopped." });
        } else if (isApiError(err) && err.code === NOT_CONFIGURED) {
          setNotConfigured(true);
          void client.invalidateQueries({ queryKey: assistantKeys.config(project) });
        } else {
          setNotice({ conversation: cid, kind: "error", message: errorMessage(err) });
        }
      } finally {
        if (abortRef.current === controller) abortRef.current = null;
        const current = turnConversation.current === cid;
        if (cid) {
          void client.invalidateQueries({ queryKey: assistantKeys.conversations(project) });
          // the stored conversation now holds this turn: show it from there
          await client.invalidateQueries({ queryKey: assistantKeys.conversation(project, cid) });
        }
        if (current) setTurn((t) => (t && stored ? null : t ? { ...t, streaming: false } : t));
      }
    },
    [client, conversation, project],
  );

  return { turn, notice, notConfigured, streaming: turn?.streaming === true, send, stop };
}
