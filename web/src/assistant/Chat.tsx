import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Link } from "react-router";

import type { Message } from "../api/assistant";
import { isApiError } from "../api/client";
import { useAssistantConfig, useConversation } from "../api/hooks/assistant";
import { useProjectPath } from "../api/project";
import { Icon } from "../components/Icon";
import { EmptyState, ErrorState, MissingFeature, Skeleton } from "../components/States";
import { AssistantBlocks } from "./blocks";
import { useChat } from "./useChat";

/** Starter prompts of an empty conversation: generic questions every project can answer. */
const STARTERS = [
  "What data is in this project? List the schemas and the main tables.",
  "Did any pipeline run fail recently? Show me why.",
  "Profile the largest table: row count, columns and null rates.",
  "Suggest a dashboard for the most important table.",
];

/** Distance from the bottom (px) under which the thread follows new content. */
const STICK_PX = 48;

function NotConfigured({ compact }: { compact: boolean }) {
  const path = useProjectPath();
  return (
    <EmptyState title="The assistant is not set up">
      {compact ? null : (
        <p className="small">
          Pick an LLM provider and a model for this project. API keys are kept in the project&apos;s <code>.env</code>.
        </p>
      )}
      <div className="empty-actions">
        <Link className="btn btn-primary btn-sm" to={path("/settings/assistant")}>
          <Icon name="settings" size={12} /> Settings → Assistant
        </Link>
      </div>
    </EmptyState>
  );
}

function UserMessage({ message }: { message: Message }) {
  const text = message.content.map((b) => (b.type === "text" ? b.text : "")).join("\n");
  return (
    <div className="chat-msg chat-user">
      <div className="chat-bubble">{text}</div>
    </div>
  );
}

function AssistantMessage({ message, streaming = false }: { message: Message; streaming?: boolean }) {
  return (
    <div className="chat-msg chat-assistant">
      <AssistantBlocks blocks={message.content} streaming={streaming} />
      {streaming && message.content.length === 0 ? (
        <span className="chat-thinking muted small" role="status">
          <span className="spinner spinner-xs" aria-hidden="true" /> Thinking…
        </span>
      ) : null}
    </div>
  );
}

/**
 * A conversation with the assistant: the thread, starter prompts, and the composer
 * (Enter sends, Shift+Enter starts a new line; Stop aborts the reply). With no
 * conversation, the first message creates one.
 */
export function Chat({
  conversation,
  onConversation,
  compact = false,
  autoFocus = false,
}: {
  conversation: string | null;
  onConversation: (id: string) => void;
  compact?: boolean;
  autoFocus?: boolean;
}) {
  const config = useAssistantConfig();
  const stored = useConversation(conversation);
  const storedMessages = useMemo(() => stored.data?.messages ?? [], [stored.data]);
  const storedIds = useMemo(() => storedMessages.map((m) => m.id), [storedMessages]);
  const chat = useChat({ conversation, storedIds, onCreated: onConversation });
  const [draft, setDraft] = useState("");
  const threadRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const stick = useRef(true);
  const [away, setAway] = useState(false);

  const { turn, notice } = chat;
  const messages = useMemo(() => {
    if (!turn) return storedMessages;
    const base = new Set(turn.baseIds);
    return storedMessages.filter((m) => base.has(m.id));
  }, [storedMessages, turn]);

  const onScroll = () => {
    const el = threadRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_PX;
    stick.current = atBottom;
    setAway(!atBottom);
  };

  const toBottom = useCallback(() => {
    const el = threadRef.current;
    if (el) el.scrollTop = el.scrollHeight;
    stick.current = true;
    setAway(false);
  }, []);

  // follow new content unless the user scrolled up to read
  useLayoutEffect(() => {
    if (stick.current) toBottom();
  }, [messages, turn, notice, toBottom]);

  const ready = config.data?.configured === true && !chat.notConfigured;
  // focus the composer once it is there (after the config loaded) and on every conversation
  useEffect(() => {
    if (autoFocus && ready) inputRef.current?.focus();
  }, [autoFocus, conversation, ready]);

  if (isApiError(config.error) && config.error.isMissingEndpoint) return <MissingFeature feature="Assistant features" />;
  if (config.error) return <ErrorState error={config.error} title="Could not load the assistant settings" />;
  if (!config.data) return <Skeleton height={120} />;
  if (!ready) return <NotConfigured compact={compact} />;

  const submit = (text = draft) => {
    if (!text.trim() || chat.streaming) return;
    stick.current = true;
    void chat.send(text);
    setDraft("");
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  const loading = Boolean(conversation) && stored.isLoading && !turn;
  const empty = !loading && messages.length === 0 && !turn;

  return (
    <div className={`chat${compact ? " chat-compact" : ""}`}>
      <div
        className="chat-thread"
        ref={threadRef}
        onScroll={onScroll}
        role="log"
        aria-label="Conversation"
        aria-busy={chat.streaming}
      >
        {stored.error ? <ErrorState error={stored.error} title="Could not load the conversation" compact /> : null}
        {loading ? <Skeleton height={60} /> : null}
        {empty ? (
          <div className="chat-empty">
            <p className="muted small">
              Ask about this project&apos;s data, pipelines and dashboards. The assistant runs read-only SQL and reads logs to
              answer.
            </p>
            <div className="chat-starters" role="group" aria-label="Suggested prompts">
              {STARTERS.map((prompt) => (
                <button key={prompt} type="button" className="chat-starter" onClick={() => submit(prompt)}>
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        ) : null}
        {messages.map((m) =>
          m.role === "user" ? <UserMessage key={m.id} message={m} /> : <AssistantMessage key={m.id} message={m} />,
        )}
        {turn ? (
          <>
            <UserMessage message={turn.user} />
            {turn.streaming || turn.assistant.length > 0 ? (
              <AssistantMessage
                message={{ id: "streaming", role: "assistant", created_at: turn.user.created_at, content: turn.assistant }}
                streaming={turn.streaming}
              />
            ) : null}
          </>
        ) : null}
        {notice ? (
          notice.kind === "stopped" ? (
            <p className="chat-note muted small" role="status">
              {notice.message}
            </p>
          ) : (
            <div className="notice notice-error" role="alert">
              <div className="notice-title">
                <Icon name="alert" /> The assistant could not answer
              </div>
              <pre className="notice-message">{notice.message}</pre>
            </div>
          )
        ) : null}
      </div>
      {away && (chat.streaming || messages.length > 0) ? (
        <button type="button" className="btn btn-sm chat-jump" onClick={toBottom}>
          <Icon name="arrowDown" size={12} /> Latest
        </button>
      ) : null}
      <form
        className="chat-composer"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <textarea
          ref={inputRef}
          className="input textarea chat-input"
          aria-label="Message the assistant"
          placeholder="Ask about your data…  (Enter to send, Shift+Enter for a new line)"
          rows={compact ? 2 : 3}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
        />
        {chat.streaming ? (
          <button type="button" className="btn btn-danger chat-send" onClick={chat.stop}>
            <Icon name="stop" size={12} /> Stop
          </button>
        ) : (
          <button type="submit" className="btn btn-primary chat-send" disabled={!draft.trim()}>
            <Icon name="send" size={12} /> Send
          </button>
        )}
      </form>
    </div>
  );
}
