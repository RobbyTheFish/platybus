import { useMemo } from "react";

import type { MarkdownSpec } from "../../api/types";
import { renderMarkdown } from "../../lib/markdown";

export function MarkdownWidget({ spec }: { spec: MarkdownSpec }) {
  const html = useMemo(() => renderMarkdown(spec.content), [spec.content]);
  return <div className="markdown" dangerouslySetInnerHTML={{ __html: html }} />;
}
