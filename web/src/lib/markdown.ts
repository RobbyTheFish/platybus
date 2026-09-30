import DOMPurify from "dompurify";
import { marked } from "marked";

/** Markdown → sanitized HTML (scripts, event handlers and styles are stripped). */
export function renderMarkdown(content: string): string {
  const html = marked.parse(content, { async: false, gfm: true, breaks: false });
  return DOMPurify.sanitize(html, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ["style", "iframe", "form", "input", "script"],
    FORBID_ATTR: ["style"],
  });
}
