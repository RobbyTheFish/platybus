import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

import { expect, test } from "@playwright/test";

import { createProject, deleteProject, uniqueId } from "./helpers";

/**
 * A scripted OpenAI-compatible Chat Completions server: the first turn calls `run_sql`,
 * the second `save_dashboard`, the third answers. No real LLM is involved.
 */
const SQL = "select count(*) as orders from jaffle_shop.orders";
const DASHBOARD = {
  title: "E2E orders",
  widgets: [{ type: "kpi", title: "Orders", sql: "select count(*) from jaffle_shop.orders" }],
};
const ANSWER = "There are 1000 orders. I saved the dashboard E2E orders.";

function chunk(delta: object, finish: string | null = null): string {
  const body = { id: "mock", object: "chat.completion.chunk", created: 0, model: "mock-model",
    choices: [{ index: 0, delta, finish_reason: finish }] };
  return `data: ${JSON.stringify(body)}\n\n`;
}

function handle(req: IncomingMessage, res: ServerResponse): void {
  let raw = "";
  req.on("data", (part: Buffer) => (raw += part.toString()));
  req.on("end", () => {
    if (req.method !== "POST") {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ object: "list", data: [{ id: "mock-model", object: "model" }] }));
      return;
    }
    const body = JSON.parse(raw) as { messages?: { role: string }[] };
    const toolTurns = (body.messages ?? []).filter((m) => m.role === "tool").length;
    const call =
      toolTurns === 0 ? { id: "c1", name: "run_sql", args: { sql: SQL } }
      : toolTurns === 1 ? { id: "c2", name: "save_dashboard", args: { name: "e2e_orders", spec: DASHBOARD } }
      : null;
    res.writeHead(200, { "content-type": "text/event-stream" });
    res.write(chunk({ role: "assistant", content: "" }));
    if (call) {
      res.write(chunk({ tool_calls: [{ index: 0, id: call.id, type: "function",
        function: { name: call.name, arguments: JSON.stringify(call.args) } }] }));
      res.write(chunk({}, "tool_calls"));
    } else {
      res.write(chunk({ content: ANSWER }));
      res.write(chunk({}, "stop"));
    }
    res.end("data: [DONE]\n\n");
  });
}

let server: Server;
let llmUrl = "";

test.beforeAll(async () => {
  server = createServer(handle);
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  llmUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}/v1`;
});

test.afterAll(async () => {
  await new Promise<void>((resolve) => server.close(() => resolve()));
});

test("the assistant runs SQL and saves a dashboard", async ({ page, request }) => {
  const id = uniqueId("ai");
  await createProject(request, { id, dataset: "jaffle_shop" });
  try {
    const config = await request.put(`/api/projects/${id}/assistant/config`, {
      data: {
        enabled: true,
        provider: "openai",
        model: "mock-model",
        settings: { api_key: "sk-e2e-mock", base_url: llmUrl },
        allow_dashboard_writes: true,
        max_steps: 6,
        row_limit: 50,
      },
    });
    expect(config.status(), await config.text()).toBe(200);

    await page.goto(`/p/${id}/assistant`);
    const input = page.getByRole("textbox", { name: "Message the assistant" });
    await input.fill("How many orders are there? Make a dashboard.");
    await input.press("Enter");

    await expect(page.getByText(ANSWER)).toBeVisible({ timeout: 60_000 });
    await expect(page.getByText("run_sql", { exact: true })).toBeVisible();
    await expect(page.getByText("save_dashboard", { exact: true })).toBeVisible();

    await page.getByRole("link", { name: /E2E orders/ }).click();
    await expect(page).toHaveURL(new RegExp(`/p/${id}/dashboards/e2e_orders`));
    await expect(page.getByText("Orders", { exact: true })).toBeVisible();
  } finally {
    await deleteProject(request, id);
  }
});
