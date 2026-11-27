import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AssistantConfig, Block, ConversationSummary, Message } from "../api/assistant";
import {
  assistantConfig,
  assistantMessage,
  controlledStream,
  sseResponse,
  summary,
  userMessage,
  type SseItem,
} from "../test/assistant";
import { apiError, inProject, json, mockApi, renderApp, type Call } from "../test/utils";
import { AssistantPage } from "./AssistantPage";

function ui() {
  return (
    <Routes>
      <Route path="/p/test/assistant/:conversation?" element={<AssistantPage />} />
      <Route path="/p/test/sql" element={<p>SQL editor page</p>} />
      <Route path="*" element={<p>elsewhere</p>} />
    </Routes>
  );
}

const TABLE_BLOCKS: Block[] = [
  { type: "text", text: "Here are the **top** customers <img src=x onerror=alert(1)>" },
  { type: "tool_call", id: "t1", name: "run_sql", input: { sql: "select name, total from customers order by total desc" } },
  {
    type: "tool_result",
    tool_call_id: "t1",
    name: "run_sql",
    ok: true,
    summary: "2 rows",
    data: {
      kind: "table",
      columns: [
        { name: "name", type: "VARCHAR" },
        { name: "total", type: "DOUBLE" },
      ],
      rows: [
        ["Ada", 120.5],
        ["Grace", 99],
      ],
      row_count: 10,
      truncated: true,
      sql: "select name, total from customers order by total desc",
    },
  },
  { type: "tool_call", id: "t2", name: "save_dashboard", input: { name: "orders" } },
  {
    type: "tool_result",
    tool_call_id: "t2",
    name: "save_dashboard",
    ok: true,
    summary: "saved",
    data: { kind: "dashboard", name: "orders", title: "Orders overview", path: "dashboards/orders.yml", url: "/p/test/dashboards/orders" },
  },
  { type: "tool_call", id: "t3", name: "read_server_log", input: { tail: 2 } },
  {
    type: "tool_result",
    tool_call_id: "t3",
    name: "read_server_log",
    ok: true,
    summary: "2 lines",
    data: { kind: "log", source: "server", lines: ["INFO started", "ERROR boom"] },
  },
  { type: "tool_call", id: "t4", name: "list_pipelines", input: {} },
  {
    type: "tool_result",
    tool_call_id: "t4",
    name: "list_pipelines",
    ok: true,
    summary: "1 pipeline",
    data: { kind: "json", value: { pipelines: ["daily"] } },
  },
  { type: "tool_call", id: "t5", name: "describe_table", input: { table: "nope" } },
  { type: "tool_result", tool_call_id: "t5", name: "describe_table", ok: false, summary: "table nope does not exist", data: null },
];

/** The SSE events of a reply made of these blocks (text in two deltas). */
function eventsOf(blocks: Block[], userId = "u1"): SseItem[] {
  const items: SseItem[] = [["message", { id: userId, role: "user" }]];
  for (const block of blocks) {
    if (block.type === "text") {
      const half = Math.floor(block.text.length / 2);
      items.push(["text", { delta: block.text.slice(0, half) }], ["text", { delta: block.text.slice(half) }]);
    } else {
      const data: Record<string, unknown> = { ...block };
      delete data.type;
      items.push([block.type, data]);
    }
  }
  items.push(["done", { message_id: "a1", stop_reason: "end_turn", usage: { input_tokens: 10, output_tokens: 20 } }]);
  return items;
}

interface Server {
  config: AssistantConfig;
  conversations: ConversationSummary[];
  messages: Record<string, Message[]>;
  reply: (call: Call, cid: string) => Response;
}

function serve(server: Server) {
  return mockApi((call) => {
    if (call.path === "/api/assistant/config") return json(server.config);
    if (call.path === "/api/assistant/conversations" && call.method === "GET") return json(server.conversations);
    if (call.path === "/api/assistant/conversations" && call.method === "POST") {
      const title = (call.body as { title?: string }).title ?? "New conversation";
      const created = summary(`c${server.conversations.length + 1}`, title, { message_count: 0 });
      server.conversations = [created, ...server.conversations];
      server.messages[created.id] = [];
      return json(created, 201);
    }
    const one = /^\/api\/assistant\/conversations\/([^/]+)(\/messages)?$/.exec(call.path);
    if (one) {
      const cid = decodeURIComponent(one[1] ?? "");
      const found = server.conversations.find((c) => c.id === cid);
      if (!found) return apiError(404, "unknown conversation", "not_found");
      if (one[2] && call.method === "POST") return server.reply(call, cid);
      if (call.method === "GET") return json({ ...found, messages: server.messages[cid] ?? [] });
      if (call.method === "PATCH") {
        const renamed = { ...found, title: (call.body as { title: string }).title };
        server.conversations = server.conversations.map((c) => (c.id === cid ? renamed : c));
        return json(renamed);
      }
      if (call.method === "DELETE") {
        server.conversations = server.conversations.filter((c) => c.id !== cid);
        return json(null, 204);
      }
    }
    return undefined;
  });
}

function location() {
  return screen.getByTestId("location").textContent;
}

describe("assistant page", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("starts a conversation and renders the streamed reply: text, tool calls and every result kind", async () => {
    const server: Server = {
      config: assistantConfig(),
      conversations: [],
      messages: {},
      reply: (call, cid) => {
        const text = (call.body as { content: string }).content;
        server.messages[cid] = [userMessage("u1", text), assistantMessage("a1", TABLE_BLOCKS)];
        return sseResponse(eventsOf(TABLE_BLOCKS));
      },
    };
    const calls = serve(server);
    const { router } = renderApp(ui(), inProject("/assistant"));

    const input = await screen.findByRole("textbox", { name: "Message the assistant" });
    expect(screen.getByRole("group", { name: "Suggested prompts" })).toBeInTheDocument();
    await userEvent.type(input, "Who are our top customers?{Enter}");

    // the first message creates the conversation (titled from it) and puts it in the address
    await waitFor(() => expect(location()).toBe("/p/test/assistant/c1"));
    const created = calls.find((c) => c.method === "POST" && c.path === "/api/assistant/conversations");
    expect(created?.body).toEqual({ title: "Who are our top customers?" });
    const post = calls.find((c) => c.path === "/api/assistant/conversations/c1/messages");
    expect(post?.body).toEqual({ content: "Who are our top customers?" });
    expect(post?.raw).toBe("/api/projects/test/assistant/conversations/c1/messages");

    const thread = screen.getByRole("log", { name: "Conversation" });
    // markdown, with raw HTML shown as text and never turned into elements
    expect(await within(thread).findByText("top", { selector: "strong" })).toBeInTheDocument();
    expect(thread.querySelector("img")).toBeNull();
    expect(thread).toHaveTextContent("<img src=x onerror=alert(1)>");
    expect(within(thread).getAllByText("Who are our top customers?")).toHaveLength(1);

    // table: grid, row count, SQL, "Open in SQL editor"
    const grid = within(thread).getByRole("table", { name: "Result of run_sql" });
    expect(within(grid).getByText("Ada")).toBeInTheDocument();
    expect(within(thread).getByText("First 2 of 10 rows")).toBeInTheDocument();
    // tool input is collapsed until opened
    const input1 = within(thread).getByLabelText("Input of run_sql");
    expect(input1).not.toBeVisible();
    await userEvent.click(within(thread).getByText("run_sql", { selector: "summary span" }));
    expect(input1).toBeVisible();
    expect(input1).toHaveTextContent("order by total desc");

    // dashboard card, log, json, failed call
    expect(within(thread).getByRole("link", { name: /Orders overview/ })).toHaveAttribute("href", "/p/test/dashboards/orders");
    expect(within(thread).getByLabelText("Log server")).toHaveTextContent("ERROR boom");
    expect(within(thread).getByLabelText("Data of list_pipelines")).toHaveTextContent('"daily"');
    expect(within(thread).getByText("table nope does not exist")).toBeInTheDocument();
    expect(within(thread).getAllByText("failed")).toHaveLength(1);

    await userEvent.click(within(thread).getByRole("button", { name: /Open in SQL editor/ }));
    expect(await screen.findByText("SQL editor page")).toBeInTheDocument();
    expect(router.state.location.state).toEqual({ sql: "select name, total from customers order by total desc" });
    expect(calls.every((c) => !c.raw.startsWith("/api/assistant/conversations"))).toBe(true);
  });

  it("streams progressively and stops on request", async () => {
    let stream: ReturnType<typeof controlledStream> | null = null;
    const server: Server = {
      config: assistantConfig(),
      conversations: [summary("c1", "Earlier chat")],
      messages: { c1: [userMessage("u0", "Hi"), assistantMessage("a0", [{ type: "text", text: "Hello there" }])] },
      reply: (call, cid) => {
        stream = controlledStream(call.signal);
        server.messages[cid] = [
          ...(server.messages[cid] ?? []),
          userMessage("u1", "Count orders"),
        ];
        return stream.response;
      },
    };
    const calls = serve(server);
    renderApp(ui(), inProject("/assistant/c1"));

    expect(await screen.findByText("Hello there")).toBeInTheDocument();
    await userEvent.type(screen.getByRole("textbox", { name: "Message the assistant" }), "Count orders{Enter}");
    await waitFor(() => expect(stream).not.toBeNull());
    const thread = screen.getByRole("log", { name: "Conversation" });
    expect(await within(thread).findByText("Thinking…")).toBeInTheDocument();

    await act(async () => {
      stream?.send("message", { id: "u1", role: "user" });
      stream?.send("text", { delta: "Counting " });
      stream?.send("tool_call", { id: "t1", name: "run_sql", input: { sql: "select count(*) from orders" } });
    });
    expect(await within(thread).findByText("Counting")).toBeInTheDocument();
    expect(within(thread).getByText("running")).toBeInTheDocument();

    // the composer is cleared, and Stop replaces Send while the reply streams
    expect(screen.getByRole("textbox", { name: "Message the assistant" })).toHaveValue("");
    server.messages.c1 = [
      ...(server.messages.c1 ?? []),
      assistantMessage("a1", [{ type: "text", text: "Counting (stopped)" }]),
    ];
    await userEvent.click(screen.getByRole("button", { name: /Stop/ }));
    const post = calls.find((c) => c.path === "/api/assistant/conversations/c1/messages");
    expect(post?.signal?.aborted).toBe(true);
    expect(await screen.findByText("Stopped.")).toBeInTheDocument();
    // what the server kept is shown from the stored conversation
    expect(await within(thread).findByText("Counting (stopped)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Send/ })).toBeInTheDocument();
    expect(within(thread).getAllByText("Count orders")).toHaveLength(1);
  });

  it("shows an error event of the stream", async () => {
    const server: Server = {
      config: assistantConfig(),
      conversations: [summary("c1", "Chat", { message_count: 0 })],
      messages: { c1: [] },
      reply: () =>
        sseResponse([
          ["message", { id: "u1", role: "user" }],
          ["text", { delta: "Let me" }],
          ["error", { code: "llm_error", message: "provider rate limit exceeded" }],
        ]),
    };
    serve(server);
    renderApp(ui(), inProject("/assistant/c1"));
    await userEvent.type(await screen.findByRole("textbox", { name: "Message the assistant" }), "Hi{Enter}");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The assistant could not answer");
    expect(alert).toHaveTextContent("provider rate limit exceeded");
  });

  it("sends a starter prompt; Shift+Enter adds a line instead of sending", async () => {
    const server: Server = {
      config: assistantConfig(),
      conversations: [],
      messages: {},
      reply: () => sseResponse([["done", { message_id: "a1", stop_reason: "end_turn", usage: null }]]),
    };
    const calls = serve(server);
    renderApp(ui(), inProject("/assistant"));
    const input = await screen.findByRole("textbox", { name: "Message the assistant" });
    await userEvent.type(input, "first{Shift>}{Enter}{/Shift}second");
    expect(input).toHaveValue("first\nsecond");
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    await userEvent.clear(input);
    const starters = screen.getByRole("group", { name: "Suggested prompts" });
    const first = within(starters).getAllByRole("button")[0] as HTMLElement;
    await userEvent.click(first);
    await waitFor(() =>
      expect(calls.find((c) => c.path.endsWith("/messages"))?.body).toEqual({ content: first.textContent }),
    );
  });

  it("explains how to set up an assistant that is not configured", async () => {
    serve({ config: assistantConfig({ configured: false, provider: null }), conversations: [], messages: {}, reply: () => json({}) });
    renderApp(ui(), inProject("/assistant"));
    expect(await screen.findByText("The assistant is not set up")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Settings → Assistant/ })).toHaveAttribute("href", "/p/test/settings/assistant");
    expect(screen.queryByRole("textbox", { name: "Message the assistant" })).not.toBeInTheDocument();
  });

  it("switches to the set-up state when the server answers assistant_not_configured", async () => {
    serve({
      config: assistantConfig(),
      conversations: [summary("c1", "Chat", { message_count: 0 })],
      messages: { c1: [] },
      reply: () => apiError(400, "no provider is configured", "assistant_not_configured"),
    });
    renderApp(ui(), inProject("/assistant/c1"));
    await userEvent.type(await screen.findByRole("textbox", { name: "Message the assistant" }), "Hi{Enter}");
    expect(await screen.findByText("The assistant is not set up")).toBeInTheDocument();
  });

  it("lists, renames and deletes conversations", async () => {
    const server: Server = {
      config: assistantConfig(),
      conversations: [summary("c1", "Revenue questions"), summary("c2", "Failed runs", { message_count: 1 })],
      messages: { c1: [userMessage("u1", "Revenue?")], c2: [userMessage("u2", "Why?")] },
      reply: () => json({}),
    };
    const calls = serve(server);
    renderApp(ui(), inProject("/assistant/c1"));

    const list = await screen.findByRole("complementary", { name: "Conversations" });
    expect(await within(list).findByRole("link", { name: /Failed runs/ })).toHaveAttribute("href", "/p/test/assistant/c2");
    expect(within(list).getByText(/1 message$/)).toBeInTheDocument();

    await userEvent.click(within(list).getByRole("button", { name: "Rename Failed runs" }));
    const dialog = screen.getByRole("dialog", { name: "Rename conversation" });
    const title = within(dialog).getByLabelText("Title");
    await userEvent.clear(title);
    await userEvent.type(title, "Broken pipelines");
    await userEvent.click(within(dialog).getByRole("button", { name: "Rename" }));
    await waitFor(() => expect(within(list).getByRole("link", { name: /Broken pipelines/ })).toBeInTheDocument());
    expect(calls.find((c) => c.method === "PATCH")).toMatchObject({
      path: "/api/assistant/conversations/c2",
      body: { title: "Broken pipelines" },
    });

    // deleting the open conversation asks first, then returns to a new chat
    await userEvent.click(within(list).getByRole("button", { name: "Delete Revenue questions" }));
    const confirm = screen.getByRole("dialog", { name: "Delete conversation" });
    expect(confirm).toHaveTextContent("cannot be undone");
    await userEvent.click(within(confirm).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(location()).toBe("/p/test/assistant"));
    expect(calls.find((c) => c.method === "DELETE")?.path).toBe("/api/assistant/conversations/c1");
    expect(within(list).queryByRole("link", { name: /Revenue questions/ })).not.toBeInTheDocument();
  });
});
