import { useState } from "react";
import { Link } from "react-router";

import { useConversations } from "../api/hooks/assistant";
import { ProjectContext, projectPath } from "../api/project";
import { Icon } from "../components/Icon";
import { Chat } from "./Chat";

function PanelBody({ project, onClose }: { project: string; onClose: () => void }) {
  const [conversation, setConversation] = useState<string | null>(null);
  const conversations = useConversations();
  const list = conversations.data ?? [];
  const full = projectPath(project, conversation ? `/assistant/${encodeURIComponent(conversation)}` : "/assistant");
  return (
    <>
      <div className="assistant-panel-head">
        <Icon name="sparkle" />
        <h2 className="assistant-panel-title">Assistant</h2>
        <span className="toolbar-spacer" />
        <button
          type="button"
          className="btn btn-ghost btn-icon btn-sm"
          aria-label="New chat"
          title="New chat"
          onClick={() => setConversation(null)}
        >
          <Icon name="plus" />
        </button>
        <Link className="btn btn-ghost btn-icon btn-sm" to={full} aria-label="Open the assistant page" title="Open full page">
          <Icon name="external" />
        </Link>
        <button
          type="button"
          className="btn btn-ghost btn-icon btn-sm"
          aria-label="Close assistant"
          title="Close (Ctrl+I)"
          onClick={onClose}
        >
          <Icon name="close" />
        </button>
      </div>
      {list.length > 0 ? (
        <select
          className="input input-sm assistant-panel-select"
          aria-label="Conversation"
          value={conversation ?? ""}
          onChange={(e) => setConversation(e.target.value || null)}
        >
          <option value="">New conversation</option>
          {list.map((c) => (
            <option key={c.id} value={c.id}>
              {c.title || "Untitled"}
            </option>
          ))}
        </select>
      ) : null}
      <Chat conversation={conversation} onConversation={setConversation} compact autoFocus />
    </>
  );
}

/**
 * "Ask assistant" side panel of a project, opened from the top bar or with Ctrl/Cmd+I,
 * so the chat sits next to the catalog, the SQL editor or a dashboard.
 */
export function AssistantPanel({ project, onClose }: { project: string; onClose: () => void }) {
  return (
    <ProjectContext.Provider value={project}>
      <aside
        className="assistant-panel"
        aria-label="Assistant panel"
        onKeyDown={(e) => {
          if (e.key === "Escape") onClose();
        }}
      >
        {/* a fresh panel per project: no conversation leaks from one project to another */}
        <PanelBody key={project} project={project} onClose={onClose} />
      </aside>
    </ProjectContext.Provider>
  );
}
