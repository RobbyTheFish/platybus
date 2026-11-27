import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Store } from "../api/types";
import { catalog, duckdb, store } from "../test/fixtures";
import { apiError, json, mockApi, renderApp } from "../test/utils";
import { StoresPage } from "./StoresPage";

function server(initial: Store[]) {
  let list = [...initial];
  const calls = mockApi((call) => {
    if (call.path === "/api/services") return json(catalog);
    if (call.path === "/api/stores" && call.method === "GET") return json(list);
    if (call.path === "/api/stores" && call.method === "POST") {
      const body = call.body as { name: string; settings: { path?: string } };
      if (body.settings.path === "/bad") return apiError(400, "store wh: invalid configuration\n  - path: not writable", "config_error");
      const added = store({ name: body.name, type: "duckdb", title: "DuckDB", category: "warehouse", primary: false, capabilities: duckdb.capabilities });
      list = [...list, added];
      return json(added, 201);
    }
    if (call.path === "/api/stores/wh:set-default" && call.method === "POST") {
      list = list.map((s) => ({ ...s, primary: s.name === "wh" }));
      return json(list);
    }
    if (call.path === "/api/stores/lake:test") return json({ name: "lake", ok: false, message: "catalog locked", latency_ms: 3 });
    return undefined;
  });
  return calls;
}

describe("stores page", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("lists stores with capabilities and tests one", async () => {
    server([store()]);
    renderApp(<StoresPage />);
    const row = (await screen.findByRole("link", { name: "lake" })).closest("tr") as HTMLElement;
    expect(within(row).getByText("primary")).toBeInTheDocument();
    expect(within(row).getByText("Snapshots & time travel")).toBeInTheDocument();
    expect(within(row).getByText("file:///data/")).toBeInTheDocument();
    // the primary store cannot be removed
    expect(within(row).getByRole("button", { name: "Remove store lake" })).toBeDisabled();
    await userEvent.click(within(row).getByRole("button", { name: /Test/ }));
    expect(await within(row).findByText("catalog locked")).toBeInTheDocument();
  });

  it("adds a store from the catalog form, showing field errors from the server", async () => {
    const calls = server([store()]);
    renderApp(<StoresPage />);
    await userEvent.click(await screen.findByRole("button", { name: /Add store/ }));
    const dialog = await screen.findByRole("dialog", { name: "Add store" });
    await userEvent.click(await within(dialog).findByRole("radio", { name: /DuckDB/ }));
    expect(within(dialog).getByLabelText(/^Store name/)).toHaveValue("warehouse");
    await userEvent.clear(within(dialog).getByLabelText(/^Store name/));
    await userEvent.type(within(dialog).getByLabelText(/^Store name/), "wh");
    await userEvent.type(within(dialog).getByLabelText(/^Path/), "/bad");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add and attach" }));
    expect(await within(dialog).findByText("not writable")).toBeInTheDocument();

    await userEvent.clear(within(dialog).getByLabelText(/^Path/));
    await userEvent.type(within(dialog).getByLabelText(/^Path/), "/ok");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add and attach" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add store" })).not.toBeInTheDocument());
    expect(calls.filter((c) => c.method === "POST").at(-1)?.body).toEqual({
      name: "wh",
      type: "duckdb",
      settings: { path: "/ok", read_only: false },
      sandbox: false,
      make_default: false,
    });
    expect(await screen.findByRole("link", { name: "wh" })).toBeInTheDocument();
  });

  it("makes a store primary only after confirmation", async () => {
    const calls = server([store(), store({ name: "wh", type: "duckdb", title: "DuckDB", primary: false })]);
    renderApp(<StoresPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Make primary" }));
    const dialog = await screen.findByRole("dialog", { name: "Change the primary store" });
    expect(dialog).toHaveTextContent("lake.schema.table");
    expect(calls.some((c) => c.path.endsWith(":set-default"))).toBe(false);
    await userEvent.click(within(dialog).getByRole("button", { name: "Make primary" }));
    await waitFor(() => expect(calls.some((c) => c.raw === "/api/projects/test/stores/wh:set-default")).toBe(true));
  });
});
