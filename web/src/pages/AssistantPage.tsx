import { useState, type FormEvent } from "react";
import { Link, NavLink, useNavigate, useParams } from "react-router";

import type { ConversationSummary } from "../api/assistant";
import { isApiError } from "../api/client";
import { useConversations, useDeleteConversation, useRenameConversation } from "../api/hooks/assistant";
import { useProjectPath } from "../api/project";
import { Chat } from "../assistant/Chat";
import { ConfirmDialog, Dialog } from "../components/Dialog";
import { Field } from "../components/Field";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { ErrorState, MissingFeature, Skeleton } from "../components/States";
import { formatRelative } from "../lib/format";

function RenameDialog({ conversation, onClose }: { conversation: ConversationSummary | null; onClose: () => void }) {
  const rename = useRenameConversation();
  const [title, setTitle] = useState(conversation?.title ?? "");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!conversation || !title.trim()) return;
    rename.mutate({ id: conversation.id, title: title.trim() }, { onSuccess: onClose });
  };
  return (
    <Dialog
      open={conversation !== null}
      onClose={onClose}
      title="Rename conversation"
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" form="rename-conversation" className="btn btn-primary" disabled={!title.trim() || rename.isPending}>
            {rename.isPending ? <span className="spinner spinner-xs" /> : null}
            Rename
          </button>
        </>
      }
    >
      <form id="rename-conversation" onSubmit={submit} className="stack">
        <Field id="conversation-title" label="Title">
          <input id="conversation-title" className="input" value={title} autoFocus onChange={(e) => setTitle(e.target.value)} />
        </Field>
        {rename.error ? <ErrorState error={rename.error} title="Not renamed" compact /> : null}
      </form>
    </Dialog>
  );
}

function ConversationList({ current }: { current: string | null }) {
  const path = useProjectPath();
  const navigate = useNavigate();
  const conversations = useConversations();
  const remove = useDeleteConversation();
  const [renaming, setRenaming] = useState<ConversationSummary | null>(null);
  const [deleting, setDeleting] = useState<ConversationSummary | null>(null);

  if (isApiError(conversations.error) && conversations.error.isMissingEndpoint) return null;

  return (
    <aside className="panel chat-list" aria-label="Conversations">
      <div className="chat-list-head">
        <span className="split-side-head">Conversations</span>
        <Link className="btn btn-sm btn-primary" to={path("/assistant")}>
          <Icon name="plus" size={12} /> New chat
        </Link>
      </div>
      {conversations.error ? <ErrorState error={conversations.error} compact /> : null}
      {conversations.isLoading ? <Skeleton height={60} /> : null}
      {conversations.data?.length === 0 ? <p className="muted small">No conversations yet.</p> : null}
      <ul className="chat-list-items">
        {conversations.data?.map((c) => (
          <li key={c.id} className={`chat-list-item${c.id === current ? " active" : ""}`}>
            <NavLink to={path(`/assistant/${encodeURIComponent(c.id)}`)} className="chat-list-link" title={c.title}>
              <span className="chat-list-title">{c.title || "Untitled"}</span>
              <span className="muted small">
                {formatRelative(c.updated_at)} · {c.message_count} {c.message_count === 1 ? "message" : "messages"}
              </span>
            </NavLink>
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-xs"
              aria-label={`Rename ${c.title || "conversation"}`}
              title="Rename"
              onClick={() => setRenaming(c)}
            >
              <Icon name="edit" size={12} />
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-xs"
              aria-label={`Delete ${c.title || "conversation"}`}
              title="Delete"
              onClick={() => setDeleting(c)}
            >
              <Icon name="trash" size={12} />
            </button>
          </li>
        ))}
      </ul>
      {renaming ? <RenameDialog conversation={renaming} onClose={() => setRenaming(null)} /> : null}
      <ConfirmDialog
        open={deleting !== null}
        title="Delete conversation"
        confirmLabel="Delete"
        danger
        pending={remove.isPending}
        error={remove.error ? <ErrorState error={remove.error} title="Not deleted" compact /> : null}
        onClose={() => {
          setDeleting(null);
          remove.reset();
        }}
        onConfirm={() => {
          if (!deleting) return;
          remove.mutate(deleting.id, {
            onSuccess: () => {
              if (deleting.id === current) navigate(path("/assistant"), { replace: true });
              setDeleting(null);
            },
          });
        }}
      >
        <p>
          Delete “{deleting?.title || "Untitled"}” and its messages? This cannot be undone.
        </p>
      </ConfirmDialog>
    </aside>
  );
}

/** `/p/:project/assistant[/:conversation]`: conversations and the chat. */
export function AssistantPage() {
  const { conversation = null } = useParams();
  const path = useProjectPath();
  const navigate = useNavigate();
  const conversations = useConversations();
  if (isApiError(conversations.error) && conversations.error.isMissingEndpoint) {
    return (
      <div className="page">
        <PageHeader title="Assistant" />
        <MissingFeature feature="Assistant features" />
      </div>
    );
  }
  const title = conversations.data?.find((c) => c.id === conversation)?.title;
  return (
    <div className="page page-chat">
      <PageHeader
        title="Assistant"
        subtitle={title ?? "Ask questions about the project’s data, runs and dashboards."}
        actions={
          <Link className="btn btn-sm" to={path("/settings/assistant")}>
            <Icon name="settings" size={12} /> Settings
          </Link>
        }
      />
      <div className="chat-layout">
        <ConversationList current={conversation} />
        <section className="panel chat-main" aria-label="Chat">
          <Chat
            conversation={conversation}
            onConversation={(id) => navigate(path(`/assistant/${encodeURIComponent(id)}`), { replace: true })}
            autoFocus
          />
        </section>
      </div>
    </div>
  );
}
