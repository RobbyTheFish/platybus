import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ProjectContext } from "../api/project";
import type { DashboardDetail, WidgetQueryResponse } from "../api/types";
import { ThemeProvider } from "../theme/ThemeProvider";
import { DashboardView } from "./DashboardView";

vi.mock("../components/Chart", () => ({
  Chart: ({ label }: { label?: string }) => <div data-testid="chart" aria-label={label} />,
}));

const detail: DashboardDetail = {
  id: "sales",
  title: "Sales",
  description: "Demo",
  refresh: "5m",
  refresh_seconds: 300,
  filters: [
    { name: "period", type: "daterange", default: "all_time" },
    { name: "status", type: "select", options: ["placed", "shipped"] },
  ],
  widgets: [
    {
      id: "revenue",
      type: "kpi",
      title: "Revenue",
      description: null,
      width: 3,
      height: null,
      sql: "select 1",
      queryable: true,
      spec: { id: "revenue", type: "kpi", title: "Revenue", width: 3, format: "currency", currency: "USD" },
    },
    {
      id: "broken",
      type: "line",
      title: "Broken",
      description: null,
      width: 6,
      height: null,
      sql: "select nope",
      queryable: true,
      spec: { id: "broken", type: "line", title: "Broken", width: 6, smooth: false },
    },
    {
      id: "note",
      type: "markdown",
      title: null,
      description: null,
      width: 12,
      height: null,
      queryable: false,
      spec: { id: "note", type: "markdown", width: 12, content: "Hello **team**" },
    },
  ],
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

describe("DashboardView", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("renders filters, widgets, per-widget errors and markdown", async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        const body: unknown = init?.body ? JSON.parse(String(init.body)) : undefined;
        calls.push({ url, body });
        if (url === "/api/projects/shop/dashboards/sales") return json(detail);
        if (url.includes("revenue:query")) {
          const res: WidgetQueryResponse = {
            widget_id: "revenue",
            columns: [{ name: "value", type: "DOUBLE" }],
            rows: [[1234.5]],
            row_count: 1,
            truncated: false,
            cached: true,
            elapsed_ms: 3,
            snapshot_id: 7,
            params: {},
          };
          return json(res);
        }
        return json({ error: { code: "query_error", message: "column nope not found" } }, 400);
      }),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <ThemeProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={["/p/shop/dashboards/sales?status=shipped"]}>
            <ProjectContext.Provider value="shop">
              <Routes>
                <Route path="/p/shop/dashboards/:id" element={<DashboardView />} />
              </Routes>
            </ProjectContext.Provider>
          </MemoryRouter>
        </QueryClientProvider>
      </ThemeProvider>,
    );

    expect(await screen.findByRole("heading", { name: "Sales" })).toBeInTheDocument();
    expect(await screen.findByText("$1,234.50")).toBeInTheDocument();
    expect(await screen.findByText("column nope not found")).toBeInTheDocument();
    expect(screen.getByText("team")).toBeInTheDocument();
    expect(screen.getByLabelText("status")).toHaveValue("shipped");
    expect(screen.getByLabelText("period")).toHaveValue("all_time");
    expect(screen.getByText(/every 5m/)).toBeInTheDocument();
    const query = calls.find((c) => c.url.includes("revenue:query"));
    // every request of the page is scoped to its project
    expect(calls.every((c) => c.url.startsWith("/api/projects/shop/"))).toBe(true);
    expect(query?.body).toEqual({ filters: { status: "shipped" }, force: false });
    expect(calls.some((c) => c.url.includes("note:query"))).toBe(false);
  });
});
