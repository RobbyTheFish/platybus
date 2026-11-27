import DOMPurify from "dompurify";
import { Marked, marked } from "marked";

/** Markdown → sanitized HTML (scripts, event handlers and styles are stripped). */
export function renderMarkdown(content: string): string {
  const html = marked.parse(content, { async: false, gfm: true, breaks: false });
  return DOMPurify.sanitize(html, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ["style", "iframe", "form", "input", "script"],
    FORBID_ATTR: ["style"],
  });
}

const ESCAPES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (c) => ESCAPES[c] ?? c);
}

// Raw HTML in the text is shown as text, never interpreted.
const chat = new Marked({
  gfm: true,
  breaks: true,
  async: false,
  renderer: {
    html: ({ text }) => escapeHtml(text),
  },
});

/**
 * Markdown of the assistant's replies → sanitized HTML. Stricter than `renderMarkdown`:
 * raw HTML is escaped, and images are dropped (a reply must not make the browser load
 * URLs on its own, which could carry data out of the page).
 */
export function renderChatMarkdown(content: string): string {
  const html = chat.parse(content) as string;
  return DOMPurify.sanitize(html, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ["style", "iframe", "form", "input", "script", "img", "video", "audio", "picture", "source"],
    FORBID_ATTR: ["style", "srcset"],
  });
}
