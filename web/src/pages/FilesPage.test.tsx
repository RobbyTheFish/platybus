import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { FileContent, FileEntry } from "../api/types";
import { apiError, json, mockApi, renderApp } from "../test/utils";
import FilesPage from "./FilesPage";

// Monaco does not run in jsdom: a textarea stands in for the editor
vi.mock("../editor/CodeEditor", () => ({
  default: ({ path, value, onChange, onSave }: { path: string; value: string; onChange: (v: string) => void; onSave: () => void }) => (
    <textarea
      aria-label={`Editor ${path}`}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === "s" && e.ctrlKey) {
          e.preventDefault();
          onSave();
        }
      }}
    />
  ),
}));

const tree: FileEntry[] = [
  { path: "models", kind: "dir", size: null, modified_at: null },
  { path: "models/orders.sql", kind: "file", size: 10, modified_at: "2026-11-01T10:00:00Z" },
  { path: "platybus.yml", kind: "file", size: 10, modified_at: "2026-11-01T10:00:00Z" },
];

function content(path: string, text: string, problems: string[] = []): FileContent {
  return { path, content: text, size: text.length, modified_at: "2026-11-01T10:00:00Z", problems };
}

function server() {
  const files: Record<string, string> = { "models/orders.sql": "select 1", "platybus.yml": "name: test\n" };
  return mockApi((call) => {
    if (call.path === "/api/files?recursive=true") return json(tree);
    const read = /^\/api\/files\/content\?path=(.+)$/.exec(call.path);
    if (read && call.method === "GET") {
      const path = decodeURIComponent(read[1] ?? "");
      return json(content(path, files[path] ?? "", path.endsWith(".sql") ? ["ref('missing') is not a model"] : []));
    }
    if (call.path === "/api/files/content" && call.method === "PUT") {
      const body = call.body as { path: string; content: string; create: boolean };
      if (body.path === "platybus.yml") return apiError(400, "platybus.yml: invalid configuration\n  - name: bad", "config_error");
      files[body.path] = body.content;
      return json(content(body.path, body.content, []));
    }
    return undefined;
  });
}

describe("files editor", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("opens a file from the tree, shows its problems and saves with Ctrl+S", async () => {
    const calls = server();
    renderApp(<FilesPage />, "/p/test/files");
    await userEvent.click(await screen.findByRole("button", { name: "orders.sql" }));
    expect(screen.getByTestId("location")).toHaveTextContent("path=models%2Forders.sql");
    expect(await screen.findByText("ref('missing') is not a model")).toBeInTheDocument();

    const editor = await screen.findByLabelText("Editor models/orders.sql");
    await userEvent.type(editor, " as id");
    expect(screen.getByText("modified")).toBeInTheDocument();
    await userEvent.type(editor, "{Control>}s{/Control}");
    await waitFor(() => expect(screen.queryByText("modified")).not.toBeInTheDocument());
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ path: "models/orders.sql", content: "select 1 as id", create: false });
    // the save returned no problems
    expect(screen.queryByText("ref('missing') is not a model")).not.toBeInTheDocument();
  });

  it("keeps the buffer when a config file is rejected", async () => {
    server();
    renderApp(<FilesPage />, "/p/test/files?path=platybus.yml");
    const editor = await screen.findByLabelText("Editor platybus.yml");
    await userEvent.clear(editor);
    await userEvent.type(editor, "name: Bad");
    await userEvent.click(screen.getByRole("button", { name: /Save/ }));
    expect(await screen.findByText(/would break the project/)).toBeInTheDocument();
    expect(screen.getByLabelText("Editor platybus.yml")).toHaveValue("name: Bad");
    expect(screen.getByText("modified")).toBeInTheDocument();
  });

  it("asks before leaving unsaved changes for another file", async () => {
    server();
    renderApp(<FilesPage />, "/p/test/files?path=models/orders.sql");
    await userEvent.type(await screen.findByLabelText("Editor models/orders.sql"), "!");
    await userEvent.click(screen.getByRole("button", { name: "platybus.yml" }));
    const dialog = await screen.findByRole("dialog", { name: "Discard changes?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.getByLabelText("Editor models/orders.sql")).toHaveValue("select 1!");
    await userEvent.click(screen.getByRole("button", { name: "platybus.yml" }));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Discard changes?" })).getByRole("button", { name: "Discard" }));
    expect(await screen.findByLabelText("Editor platybus.yml")).toHaveValue("name: test\n");
  });

  it("asks before navigating away inside the app with unsaved changes", async () => {
    server();
    const { router } = renderApp(<FilesPage />, "/p/test/files?path=models/orders.sql");
    await screen.findByLabelText("Editor models/orders.sql");

    // nothing typed: navigation is free
    await act(() => router.navigate("/p/test/sql"));
    expect(screen.getByTestId("location")).toHaveTextContent("/p/test/sql");
    await act(() => router.navigate("/p/test/files?path=models/orders.sql"));
    await userEvent.type(await screen.findByLabelText("Editor models/orders.sql"), "!");

    // another page of the app is held until the user decides
    await act(() => router.navigate("/p/test/runs"));
    const dialog = await screen.findByRole("dialog", { name: "Leave with unsaved changes?" });
    expect(screen.getByTestId("location")).toHaveTextContent("/p/test/files");
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Editor models/orders.sql")).toHaveValue("select 1!");

    // the browser's back button too; "Discard and leave" goes on
    await act(() => router.navigate(-1));
    const again = await screen.findByRole("dialog", { name: "Leave with unsaved changes?" });
    await userEvent.click(within(again).getByRole("button", { name: "Discard and leave" }));
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/p/test/sql"));
  });

  it("lets a saved file go without asking", async () => {
    server();
    const { router } = renderApp(<FilesPage />, "/p/test/files?path=models/orders.sql");
    const editor = await screen.findByLabelText("Editor models/orders.sql");
    await userEvent.type(editor, "!");
    await userEvent.type(editor, "{Control>}s{/Control}");
    await waitFor(() => expect(screen.queryByText("modified")).not.toBeInTheDocument());
    await act(() => router.navigate("/p/test/runs"));
    expect(screen.getByTestId("location")).toHaveTextContent("/p/test/runs");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("creates a new file with starter content", async () => {
    const calls = server();
    renderApp(<FilesPage />, "/p/test/files?new=pipelines/");
    const dialog = await screen.findByRole("dialog", { name: "New file" });
    await userEvent.type(within(dialog).getByLabelText("New file path"), "nightly.yml");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT")?.body as { path: string; content: string; create: boolean };
    expect(put.path).toBe("pipelines/nightly.yml");
    expect(put.create).toBe(true);
    expect(put.content).toMatch(/^name: nightly/);
  });
});
