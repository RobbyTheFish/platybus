import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AssistantConfig, AssistantConfigUpdate, McpInfo } from "../api/assistant";
import { assistantConfig, provider } from "../test/assistant";
import { apiError, json, mockApi, renderApp } from "../test/utils";
import { AssistantSettingsPage } from "./AssistantSettingsPage";

const providers = [
  provider({
    key: "anthropic",
    title: "Anthropic",
    requires_key: true,
    models: ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
    default_model: "claude-sonnet-5-5",
    settings_schema: {
      type: "object",
      properties: {
        api_key: { anyOf: [{ type: "string" }, { type: "null" }], default: null, description: "Anthropic API key." },
      },
    },
  }),
  provider({
    key: "ollama",
    title: "Ollama",
    models: ["llama3.3"],
    default_model: "llama3.3",
    settings_schema: {
      type: "object",
      properties: { base_url: { type: "string", default: "http://127.0.0.1:11434/v1" } },
    },
  }),
];

const mcp: McpInfo = {
  http_url: "http://127.0.0.1:8765/mcp/test",
  stdio: { command: "platybus", args: ["mcp", "--project", "test"] },
  tools: [
    { name: "run_sql", description: "Read-only SQL.", read_only: true },
    { name: "save_dashboard", description: "Write a dashboard.", read_only: false },
  ],
  client_snippets: {
    claude_desktop: '{"mcpServers": {"platybus": {"command": "platybus"}}}',
    cursor: '{"mcpServers": {"platybus-cursor": {"url": "http://127.0.0.1:8765/mcp/test"}}}',
  },
};

function serve(initial: AssistantConfig, options: { testOk?: boolean } = {}) {
  let config = initial;
  const calls = mockApi((call) => {
    if (call.path === "/api/assistant/providers") return json(providers);
    if (call.path === "/api/assistant/config" && call.method === "GET") return json(config);
    if (call.path === "/api/assistant/config" && call.method === "PUT") {
      const body = call.body as AssistantConfigUpdate;
      if (body.model === "bad") return apiError(400, "assistant: invalid configuration\n  - api_key: rejected by provider");
      const settings = Object.fromEntries(
        Object.entries(body.settings).map(([k, v]) => [k, k === "api_key" && v ? "********" : v]),
      );
      config = { ...config, ...body, settings, configured: true, problems: [] };
      return json(config);
    }
    if (call.path === "/api/assistant/config:test") {
      return json(
        options.testOk === false
          ? { ok: false, message: "401 invalid x-api-key", model: null }
          : { ok: true, message: "Replied in 0.4 s", model: config.model },
      );
    }
    if (call.path === "/api/assistant/mcp") return json(mcp);
    return undefined;
  });
  return calls;
}

describe("assistant settings", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("never echoes a stored key: keeps it with the masked placeholder, replaces it when typed", async () => {
    const calls = serve(assistantConfig({ problems: ["the model claude-old is retired"] }));
    renderApp(<AssistantSettingsPage />, "/p/test/settings/assistant");

    expect(await screen.findByRole("radio", { name: /Anthropic/ })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: /Anthropic/ })).toHaveTextContent("API key required");
    expect(screen.getByRole("status", { name: "Problems" })).toHaveTextContent("claude-old is retired");
    const key = screen.getByLabelText("API key");
    expect(key).toHaveValue("");
    expect(key).toHaveAttribute("placeholder", expect.stringContaining("stored"));
    expect(screen.getByLabelText("Model")).toHaveValue("claude-sonnet-5-5");

    // untouched: the placeholder goes back, which means "keep"
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toHaveLength(1));
    const first = calls.find((c) => c.method === "PUT")?.body as AssistantConfigUpdate;
    expect(first.settings).toEqual({ api_key: "********" });
    expect(first).toMatchObject({ provider: "anthropic", model: "claude-sonnet-5-5", max_steps: 12, row_limit: 200, skills_enabled: ["sql-analyst"] });
    expect(await screen.findByText("Saved")).toBeInTheDocument();

    // a new key is sent once, then the input is empty again
    await userEvent.type(screen.getByLabelText("API key"), "sk-new-secret");
    await userEvent.clear(screen.getByLabelText("Model"));
    await userEvent.type(screen.getByLabelText("Model"), "claude-opus-5-5");
    await userEvent.click(screen.getByLabelText("Allow creating and updating dashboards"));
    await userEvent.clear(screen.getByLabelText("Row limit"));
    await userEvent.type(screen.getByLabelText("Row limit"), "500");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toHaveLength(2));
    const second = calls.filter((c) => c.method === "PUT")[1]?.body as AssistantConfigUpdate;
    expect(second).toMatchObject({
      model: "claude-opus-5-5",
      settings: { api_key: "sk-new-secret" },
      allow_dashboard_writes: true,
      row_limit: 500,
    });
    await waitFor(() => expect(screen.getByLabelText("API key")).toHaveValue(""));
    expect(document.body.textContent).not.toContain("sk-new-secret");
    expect(JSON.stringify({ ...localStorage })).not.toContain("sk-new-secret");
    expect(JSON.stringify({ ...sessionStorage })).not.toContain("sk-new-secret");
  });

  it("switches provider with its default model and settings, validates numbers, shows server errors", async () => {
    const calls = serve(assistantConfig());
    renderApp(<AssistantSettingsPage />, "/p/test/settings/assistant");
    await userEvent.click(await screen.findByRole("radio", { name: /Ollama/ }));
    expect(screen.getByLabelText("Model")).toHaveValue("llama3.3");
    expect(screen.queryByLabelText("API key")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Base URL")).toHaveAttribute("placeholder", expect.stringContaining("11434"));

    await userEvent.clear(screen.getByLabelText("Max steps"));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/Max steps must be a whole number/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "PUT")).toBe(false);

    await userEvent.type(screen.getByLabelText("Max steps"), "8");
    await userEvent.clear(screen.getByLabelText("Model"));
    await userEvent.type(screen.getByLabelText("Model"), "bad");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Settings were not saved")).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText("Model"));
    await userEvent.type(screen.getByLabelText("Model"), "qwen3:8b");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toHaveLength(2));
    // nothing of the other provider's settings is sent
    expect(calls.filter((c) => c.method === "PUT")[1]?.body).toMatchObject({
      provider: "ollama",
      model: "qwen3:8b",
      max_steps: 8,
      settings: {},
    });
  });

  it("tests the saved connection and reports the result", async () => {
    const calls = serve(assistantConfig(), { testOk: false });
    renderApp(<AssistantSettingsPage />, "/p/test/settings/assistant");
    const testButton = await screen.findByRole("button", { name: /Test connection/ });

    // unsaved changes first have to be saved
    await userEvent.type(screen.getByLabelText("Model"), "x");
    expect(testButton).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(testButton).toBeEnabled());

    await userEvent.click(testButton);
    const result = await screen.findByRole("status", { name: "Connection test" });
    expect(result).toHaveTextContent("Connection failed");
    expect(result).toHaveTextContent("401 invalid x-api-key");
    expect(calls.find((c) => c.path === "/api/assistant/config:test")?.raw).toBe("/api/projects/test/assistant/config:test");
  });

  it("describes the MCP server: endpoints, tools with read-only badges, copyable client config", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    serve(assistantConfig());
    renderApp(<AssistantSettingsPage />, "/p/test/settings/assistant");

    const section = await screen.findByRole("region", { name: "MCP server" });
    expect(await within(section).findByText("http://127.0.0.1:8765/mcp/test")).toBeInTheDocument();
    expect(within(section).getByText("platybus mcp --project test")).toBeInTheDocument();
    const tools = within(section).getByRole("list");
    expect(within(tools).getByText("run_sql").parentElement).toHaveTextContent("read-only");
    expect(within(tools).getByText("save_dashboard").parentElement).toHaveTextContent("writes");

    expect(within(section).getByLabelText("Claude Desktop config")).toHaveTextContent('"platybus"');
    await userEvent.click(within(section).getByRole("tab", { name: "Cursor" }));
    expect(within(section).getByLabelText("Cursor config")).toHaveTextContent("platybus-cursor");
    await userEvent.click(within(section).getByRole("button", { name: "Copy client config" }));
    expect(writeText).toHaveBeenCalledWith(mcp.client_snippets.cursor);
    expect(await within(section).findByText("Copied")).toBeInTheDocument();
    await userEvent.click(within(section).getByRole("button", { name: "Copy stdio command" }));
    expect(writeText).toHaveBeenLastCalledWith("platybus mcp --project test");
  });
});
