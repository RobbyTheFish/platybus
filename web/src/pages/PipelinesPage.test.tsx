import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { PipelineSummary, RunDetail, RunSummary } from "../api/types";
import { PipelinesPage, RunDetailPage } from "./PipelinesPage";

const run: RunSummary = {
  run_id: "r1",
  pipeline: "jaffle",
  trigger: "manual",
  status: "failed",
  started_at: "2026-09-30T10:00:00Z",
  finished_at: "2026-09-30T10:00:05Z",
  duration_ms: 5000,
  error: "check failed: unique(day)",
};

const pipelines: PipelineSummary[] = [
  {
    name: "jaffle",
    path: "pipelines/jaffle.yml",
    description: "Demo pipeline",
    schedule: "0 * * * *",
    next_run_at: null,
    last_run: run,
    steps: { seeds: 3, extract: 0, models: 5, checks: 2 },
    transform: "dbt",
  },
];

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status });
}

function renderAt(path: string, element: ReactNode, route: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={route} element={element} />
          <Route path="/runs/:id" element={<div>run page</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("pipelines UI", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("lists pipelines and runs, and starts a run", async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/pipelines") return json(pipelines);
      if (url.startsWith("/api/runs")) return json([run]);
      if (url === "/api/pipelines/jaffle:run" && init?.method === "POST") {
        return json({ run_id: "r2", pipeline: "jaffle", status: "queued" }, 202);
      }
      return json({ detail: "Not Found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderAt("/pipelines", <PipelinesPage />, "/pipelines");

    expect(await screen.findByText("Demo pipeline")).toBeInTheDocument();
    expect(screen.getByText("0 * * * *")).toBeInTheDocument();
    // the active transform engine is shown and links to where it is chosen
    const engine = screen.getByRole("link", { name: /transform: dbt/ });
    expect(engine).toHaveAttribute("href", "/plugins");
    expect(screen.getByText(/3 seeds · 0 extract · 5 models · 2 checks/)).toBeInTheDocument();
    expect(await screen.findByText("check failed: unique(day)")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Run now/ }));
    expect(await screen.findByText("run page")).toBeInTheDocument();
  });

  it("explains when the pipelines API is not available", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "Not Found" }, 404)));
    renderAt("/pipelines", <PipelinesPage />, "/pipelines");
    expect(await screen.findByText(/not available on this server/)).toBeInTheDocument();
  });

  it("shows run steps and log", async () => {
    const detail: RunDetail = {
      ...run,
      full_refresh: false,
      steps: [
        { name: "marts.orders", kind: "model", status: "success", rows: 1200, duration_ms: 40, message: null },
        { name: "unique(day)", kind: "check", status: "failed", rows: null, duration_ms: 3, message: "2 duplicates" },
      ],
      log: "10:00:00 start\n10:00:05 failed",
    };
    vi.stubGlobal("fetch", vi.fn(async () => json(detail)));
    renderAt("/runs/r1", <RunDetailPage />, "/runs/:id");
    expect(await screen.findByText("marts.orders")).toBeInTheDocument();
    expect(screen.getByText("2 duplicates")).toBeInTheDocument();
    expect(screen.getByText(/10:00:05 failed/)).toBeInTheDocument();
    expect(screen.getByText("Run failed")).toBeInTheDocument();
  });
});
