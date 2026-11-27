import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { catalog, store } from "../test/fixtures";
import { apiError, json, mockApi, renderApp } from "../test/utils";
import { SampleDataPage } from "./SampleDataPage";

describe("sample data", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("loads a dataset with its options and shows the result", async () => {
    let attempts = 0;
    const calls = mockApi((call) => {
      if (call.path === "/api/services") return json(catalog);
      if (call.path === "/api/stores") return json([store()]);
      if (call.path === "/api/datasets/shop:load" && call.method === "POST") {
        attempts += 1;
        if (attempts === 1) return apiError(400, "dataset shop: invalid options\n  - rows: too many", "invalid_request");
        return json({ dataset: "shop", store: "lake", schema: "demo", tables: { orders: 50 }, elapsed_ms: 120 });
      }
      return undefined;
    });
    renderApp(<SampleDataPage />);
    const card = await screen.findByRole("region", { name: "Shop" });
    await userEvent.click(within(card).getByRole("button", { name: "Load…" }));
    expect(within(card).getByText(/Loaded into/, { exact: false, selector: ".field-help" })).toHaveTextContent("lake");
    await userEvent.type(within(card).getByLabelText(/^Rows/), "0");
    await userEvent.click(within(card).getByRole("button", { name: /Load dataset/ }));
    expect(within(card).getByText("Must be at least 1.")).toBeInTheDocument();

    await userEvent.clear(within(card).getByLabelText(/^Rows/));
    await userEvent.type(within(card).getByLabelText(/^Rows/), "9999");
    await userEvent.click(within(card).getByRole("button", { name: /Load dataset/ }));
    expect(await within(card).findByText("too many")).toBeInTheDocument();

    await userEvent.clear(within(card).getByLabelText(/^Rows/));
    await userEvent.type(within(card).getByLabelText(/^Rows/), "50");
    await userEvent.type(within(card).getByLabelText("Schema"), "demo");
    await userEvent.click(within(card).getByRole("button", { name: /Load dataset/ }));
    expect(await within(card).findByRole("link", { name: "demo.orders" })).toHaveAttribute("href", "/p/test/catalog/demo/orders");
    expect(calls.filter((c) => c.method === "POST").at(-1)?.body).toEqual({ name: "shop", schema: "demo", options: { rows: 50 } });
  });

  it("explains when no dataset is installed", async () => {
    mockApi((call) => {
      if (call.path === "/api/services") return json({ ...catalog, datasets: [] });
      if (call.path === "/api/stores") return json([store()]);
      return undefined;
    });
    renderApp(<SampleDataPage />);
    expect(await screen.findByText("No sample datasets installed")).toBeInTheDocument();
  });
});
