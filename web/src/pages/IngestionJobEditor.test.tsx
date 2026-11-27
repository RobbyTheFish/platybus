import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ConnectionSummary, PipelineDetail } from "../api/types";
import { apiError, inProject, json, mockApi, renderApp } from "../test/utils";
import { IngestionJobEditor } from "./IngestionJobEditor";

const shop: ConnectionSummary = { name: "shop", scheme: "postgres", url: "postgres://u:***@db/shop", description: null, strategy: "attach" };

function savedDetail(spec: Record<string, unknown>): PipelineDetail {
  return {
    name: String(spec.name),
    description: null,
    schedule: (spec.schedule as string | undefined) ?? null,
    next_run_at: null,
    last_run: null,
    steps: { seeds: 0, extract: 2, models: 0, checks: 0 },
    path: `pipelines/${String(spec.name)}.yml`,
    error: null,
    transform: null,
    spec,
    models: [],
  };
}

function renderEditor(path: string) {
  return renderApp(
    <Routes>
      <Route path="/p/test/ingestion/new" element={<IngestionJobEditor />} />
      <Route path="/p/test/ingestion/:name/edit" element={<IngestionJobEditor />} />
      <Route path="/p/test/runs/:id" element={<div>run page</div>} />
    </Routes>,
    inProject(path),
  );
}

describe("ingestion job editor", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("builds a job from listed tables and saves it as a pipeline spec", async () => {
    let saved: Record<string, unknown> | null = null;
    const calls = mockApi((call) => {
      if (call.path === "/api/connections") return json([shop]);
      if (call.path === "/api/pipelines") return json([]);
      if (call.path.startsWith("/api/connections/shop/objects")) return json({ name: "shop", prefix: "", objects: ["public.orders", "public.customers"] });
      if (call.path === "/api/pipelines/load_shop" && call.method === "PUT") {
        const spec = (call.body as { spec: Record<string, unknown> }).spec;
        if (!saved) {
          saved = spec;
          return apiError(400, "pipeline load_shop: invalid configuration\n  - extract.1: Value error, column id not found", "config_error");
        }
        saved = spec;
        return json(savedDetail(spec));
      }
      if (call.path === "/api/pipelines/load_shop" && call.method === "GET" && saved) return json(savedDetail(saved));
      if (call.path === "/api/pipelines/load_shop:run") return json({ run_id: "r9", pipeline: "load_shop", status: "queued" }, 202);
      return undefined;
    });
    renderEditor("/ingestion/new");

    // the only source is picked; its objects are listed
    const orders = await screen.findByRole("checkbox", { name: "Select public.orders" });
    await userEvent.click(orders);
    await userEvent.click(screen.getByRole("checkbox", { name: "Select public.customers" }));
    const ordersLoad = screen.getByRole("group", { name: "Load public.orders" });
    expect(within(ordersLoad).getByLabelText("Target table")).toHaveValue("raw.orders");
    await userEvent.selectOptions(within(ordersLoad).getByLabelText("Mode"), "incremental");
    const customersLoad = screen.getByRole("group", { name: "Load public.customers" });
    await userEvent.selectOptions(within(customersLoad).getByLabelText("Mode"), "merge");

    await userEvent.selectOptions(screen.getByLabelText("Runs"), "0 6 * * *");
    await userEvent.type(screen.getByLabelText(/^Job name/), "load_shop");
    await userEvent.click(screen.getByRole("button", { name: /Create job/ }));
    // cursor and key are required by the modes
    expect(within(ordersLoad).getByText("Incremental loads need a cursor column.")).toBeInTheDocument();
    expect(within(customersLoad).getByText("Merge needs one or more key columns.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "PUT")).toBe(false);

    await userEvent.type(within(ordersLoad).getByLabelText(/^Cursor column/), "updated_at");
    await userEvent.type(within(customersLoad).getByLabelText(/^Key column/), "id");
    await userEvent.click(screen.getByRole("button", { name: /Create job/ }));
    // the server's message lands on the second load
    expect(await within(customersLoad).findByText("column id not found")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Create job/ }));
    expect(await screen.findByText("pipelines/load_shop.yml", { selector: ".notice-title span" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/p/test/ingestion/load_shop/edit"));
    // reopened from the saved spec, still saying it was saved
    expect(await screen.findByText("pipelines/load_shop.yml", { selector: ".notice-title span" })).toBeInTheDocument();
    expect(saved).toEqual({
      name: "load_shop",
      schedule: "0 6 * * *",
      extract: [
        { from: "shop", table: "public.orders", into: "raw.orders", mode: "incremental", cursor: "updated_at" },
        { from: "shop", table: "public.customers", into: "raw.customers", mode: "merge", key: "id" },
      ],
    });

    await userEvent.click(screen.getByRole("button", { name: /Run now/ }));
    expect(await screen.findByText("run page")).toBeInTheDocument();
  });

  it("reopens a saved job from its spec", async () => {
    const spec = {
      name: "nightly",
      schedule: "15 2 * * *",
      transform: { select: ["staging.*"] },
      extract: [{ from: "shop", query: "select * from orders", into: "raw.orders", mode: "append", retries: 4 }],
    };
    const calls = mockApi((call) => {
      if (call.path === "/api/connections") return json([shop]);
      if (call.path === "/api/pipelines") return json([savedDetail(spec)]);
      if (call.path === "/api/pipelines/nightly" && call.method === "GET") return json(savedDetail(spec));
      if (call.path.startsWith("/api/connections/shop/objects")) return json({ name: "shop", prefix: "", objects: [] });
      if (call.path === "/api/pipelines/nightly" && call.method === "PUT") return json(savedDetail((call.body as { spec: typeof spec }).spec));
      return undefined;
    });
    renderEditor("/ingestion/nightly/edit");
    expect(await screen.findByLabelText(/^Job name/)).toHaveValue("nightly");
    expect(screen.getByLabelText("Query")).toHaveValue("select * from orders");
    expect(screen.getByLabelText("Cron expression")).toHaveValue("15 2 * * *");
    await userEvent.click(screen.getByRole("button", { name: /Save changes/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const sent = (calls.find((c) => c.method === "PUT")?.body as { spec: typeof spec }).spec;
    // what the editor does not show is kept
    expect(sent.transform).toEqual({ select: ["staging.*"] });
    expect(sent.extract[0]).toEqual({ from: "shop", query: "select * from orders", into: "raw.orders", mode: "append", retries: 4 });
  });
});
