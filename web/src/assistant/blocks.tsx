import { useMemo } from "react";
import { Link, useNavigate } from "react-router";

import type { Block, ToolCallBlock, ToolData, ToolResultBlock } from "../api/assistant";
import { projectPath, useProjectId } from "../api/project";
import type { ColumnInfo, JsonValue } from "../api/types";
import { Icon } from "../components/Icon";
import { ResultsGrid } from "../components/ResultsGrid";
import { formatNumber } from "../lib/format";
import { renderChatMarkdown } from "../lib/markdown";

export function MarkdownText({ text }: { text: string }) {
  const html = useMemo(() => renderChatMarkdown(text), [text]);
  // sanitized: raw HTML escaped, scripts/handlers/styles/images removed
  return <div className="markdown chat-text" dangerouslySetInnerHTML={{ __html: html }} />;
}

function TableView({ data, tool }: { data: Extract<ToolData, { kind: "table" }>; tool: string }) {
  const project = useProjectId();
  const navigate = useNavigate();
  const shown = data.rows.length;
  return (
    <div className="tool-data stack-sm">
      <div className="tool-data-bar">
        <span className="muted small">
          {data.truncated || data.row_count > shown
            ? `First ${formatNumber(shown)} of ${formatNumber(data.row_count)} rows`
            : `${formatNumber(data.row_count)} ${data.row_count === 1 ? "row" : "rows"}`}
        </span>
        <span className="toolbar-spacer" />
        {data.sql ? (
          <button
            type="button"
            className="btn btn-xs"
            onClick={() => navigate(projectPath(project, "/sql"), { state: { sql: data.sql } })}
          >
            <Icon name="sql" size={12} /> Open in SQL editor
          </button>
        ) : null}
      </div>
      {data.sql ? (
        <details className="tool-sql">
          <summary>SQL</summary>
          <pre className="code-block">{data.sql}</pre>
        </details>
      ) : null}
      <ResultsGrid
        columns={data.columns as ColumnInfo[]}
        rows={data.rows as JsonValue[][]}
        pageSize={null}
        maxHeight={240}
        label={`Result of ${tool}`}
      />
    </div>
  );
}

function DashboardView({ data }: { data: Extract<ToolData, { kind: "dashboard" }> }) {
  const project = useProjectId();
  // only routes of this UI; anything else falls back to the dashboard's own page
  const to = data.url.startsWith("/p/") ? data.url : projectPath(project, `/dashboards/${encodeURIComponent(data.name)}`);
  return (
    <Link to={to} className="card card-link tool-dashboard">
      <span className="card-title">
        <Icon name="dashboard" />
        <span>{data.title || data.name}</span>
      </span>
      <span className="muted small mono">{data.path}</span>
    </Link>
  );
}

export function ToolDataView({ data, tool }: { data: ToolData; tool: string }) {
  switch (data.kind) {
    case "table":
      return <TableView data={data} tool={tool} />;
    case "dashboard":
      return <DashboardView data={data} />;
    case "log":
      return (
        <div className="tool-data">
          <div className="muted small mono">{data.source}</div>
          <pre className="code-block log tool-log" aria-label={`Log ${data.source}`} tabIndex={0}>
            {data.lines.join("\n")}
          </pre>
        </div>
      );
    case "json":
      return (
        <pre className="code-block tool-json" aria-label={`Data of ${tool}`} tabIndex={0}>
          {JSON.stringify(data.value, null, 2)}
        </pre>
      );
    default:
      return null;
  }
}

function inputSummary(input: ToolCallBlock["input"]): string {
  const values = Object.values(input ?? {}).filter((v) => typeof v === "string" || typeof v === "number");
  const first = values[0];
  if (first === undefined) return "";
  const text = String(first).replace(/\s+/g, " ");
  return text.length > 60 ? `${text.slice(0, 57)}…` : text;
}

/** A tool call with its input (collapsed) and, below, its result. */
function ToolStep({
  call,
  result,
  running,
}: {
  call: ToolCallBlock | null;
  result: ToolResultBlock | null;
  running: boolean;
}) {
  const name = call?.name ?? result?.name ?? "tool";
  const status = result ? (result.ok ? "ok" : "failed") : running ? "running" : "no result";
  const hint = call ? inputSummary(call.input) : "";
  return (
    <div className={`tool-step${result && !result.ok ? " tool-failed" : ""}`}>
      <details className="tool-call">
        <summary>
          <Icon name="bolt" size={12} />
          <span className="mono strong">{name}</span>
          {hint ? <span className="tool-hint muted mono">{hint}</span> : null}
          <span className={`badge ${status === "ok" ? "badge-success" : status === "failed" ? "badge-failed" : status === "running" ? "badge-running" : ""}`}>
            {status === "running" ? <span className="spinner spinner-xs" aria-hidden="true" /> : null}
            {status}
          </span>
        </summary>
        {call ? (
          <pre className="code-block" aria-label={`Input of ${name}`}>
            {JSON.stringify(call.input ?? {}, null, 2)}
          </pre>
        ) : null}
      </details>
      {result ? (
        <div className="tool-result">
          {result.summary ? <p className={`tool-summary small${result.ok ? " muted" : ""}`}>{result.summary}</p> : null}
          {result.data ? <ToolDataView data={result.data} tool={name} /> : null}
        </div>
      ) : null}
    </div>
  );
}

/** The blocks of one assistant message: text as markdown, tool calls paired with their results. */
export function AssistantBlocks({ blocks, streaming = false }: { blocks: Block[]; streaming?: boolean }) {
  const results = new Map<string, ToolResultBlock>();
  const calls = new Set<string>();
  for (const block of blocks) {
    if (block.type === "tool_result") results.set(block.tool_call_id, block);
    if (block.type === "tool_call") calls.add(block.id);
  }
  return (
    <>
      {blocks.map((block, i) => {
        if (block.type === "text") return block.text ? <MarkdownText key={i} text={block.text} /> : null;
        if (block.type === "tool_call") {
          return <ToolStep key={block.id || i} call={block} result={results.get(block.id) ?? null} running={streaming} />;
        }
        // results of a call in this message render with the call
        if (calls.has(block.tool_call_id)) return null;
        return <ToolStep key={`r-${i}`} call={null} result={block} running={false} />;
      })}
    </>
  );
}
