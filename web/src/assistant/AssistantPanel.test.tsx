import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { routes } from "../routes";
import type { Message } from "../api/assistant";
import { assistantConfig, assistantMessage, sseResponse, summary, userMessage } from "../test/assistant";
import { detail, store } from "../test/fixtures";
import { json, mockApi } from "../test/utils";
import { ThemeProvider } from "../theme/ThemeProvider";

function renderShell(path: string) {
  let messages: Message[] = [];
  const calls = mockApi((call) => {
    if (call.path === "/api/hub") {
      return json({ name: "hub", title: "Hub", version: "1.0", single: false, default_project: "test", projects: 1, auth: false });
    }
    if (call.path === "/api/projects") return json([]);
    if (call.raw === "/api/projects/test") return json(detail({ id: "test", title: "Test", stores: [store()] }));
    if (call.path === "/api/assistant/config") return json(assistantConfig());
    if (call.path === "/api/assistant/conversations" && call.method === "GET") return json([summary("c1", "Earlier")]);
    if (call.path === "/api/assistant/conversations" && call.method === "POST") return json(summary("c2", "New", { message_count: 0 }), 201);
    if (call.path === "/api/assistant/conversations/c2") return json({ ...summary("c2", "New"), messages });
    if (call.path === "/api/assistant/conversations/c2/messages") {
      messages = [
        userMessage("u1", "How many schemas?"),
        assistantMessage("a1", [{ type: "text", text: "There are 3 schemas." }]),
      ];
      return sseResponse([
        ["message", { id: "u1", role: "user" }],
        ["text", { delta: "There are 3 schemas." }],
        ["done", { message_id: "a1", stop_reason: "end_turn", usage: null }],
      ]);
    }
    return undefined;
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <ThemeProvider>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </ThemeProvider>,
  );
  return { calls, router };
}

describe("assistant side panel", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("opens from the top bar and with Ctrl/Cmd+I, and keeps the chat while navigating", async () => {
    const { calls, router } = renderShell("/p/test/settings");
    const toggle = await screen.findByRole("button", { name: "Ask assistant" });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByRole("complementary", { name: "Assistant panel" })).not.toBeInTheDocument();

    await userEvent.click(toggle);
    const panel = screen.getByRole("complementary", { name: "Assistant panel" });
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    const input = await within(panel).findByRole("textbox", { name: "Message the assistant" });
    await waitFor(() => expect(input).toHaveFocus());

    // the shortcut closes and reopens it
    await userEvent.keyboard("{Control>}i{/Control}");
    expect(screen.queryByRole("complementary", { name: "Assistant panel" })).not.toBeInTheDocument();
    await userEvent.keyboard("{Meta>}i{/Meta}");
    expect(screen.getByRole("complementary", { name: "Assistant panel" })).toBeInTheDocument();

    // chat in the panel, scoped to the project
    const reopened = screen.getByRole("complementary", { name: "Assistant panel" });
    await userEvent.type(await within(reopened).findByRole("textbox", { name: "Message the assistant" }), "How many schemas?{Enter}");
    expect(await within(reopened).findByText("There are 3 schemas.")).toBeInTheDocument();
    expect(within(reopened).getByRole("combobox", { name: "Conversation" })).toBeInTheDocument();

    // the panel stays open, with its conversation, on another page of the project
    await act(() => router.navigate("/p/test/catalog"));
    const after = screen.getByRole("complementary", { name: "Assistant panel" });
    expect(within(after).getByText("There are 3 schemas.")).toBeInTheDocument();
    expect(within(after).getByRole("link", { name: "Open the assistant page" })).toHaveAttribute("href", "/p/test/assistant/c2");

    // Escape closes it
    await userEvent.click(within(after).getByRole("textbox", { name: "Message the assistant" }));
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("complementary", { name: "Assistant panel" })).not.toBeInTheDocument();

    const assistantCalls = calls.filter((c) => c.raw.includes("assistant"));
    expect(assistantCalls.length).toBeGreaterThan(0);
    expect(assistantCalls.every((c) => c.raw.startsWith("/api/projects/test/assistant/"))).toBe(true);
  });

  it("is not offered outside a project", async () => {
    renderShell("/sandbox");
    const topbar = (await screen.findByRole("navigation", { name: "Hub" })) as HTMLElement;
    expect(within(topbar).getByRole("link", { name: "Marketplace" })).toHaveAttribute("href", "/marketplace");
    expect(screen.queryByRole("button", { name: "Ask assistant" })).not.toBeInTheDocument();
    await userEvent.keyboard("{Control>}i{/Control}");
    expect(screen.queryByRole("complementary", { name: "Assistant panel" })).not.toBeInTheDocument();
  });
});
