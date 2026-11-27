import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { createMemoryRouter, RouterProvider, useLocation } from "react-router";
import { vi } from "vitest";

import { ProjectContext } from "../api/project";

/** Project id that `renderApp` provides to the pages under test. */
export const TEST_PROJECT = "test";
const SCOPED = `/api/projects/${TEST_PROJECT}`;
/** Hub-level endpoints: everything else lives under a project (un-scoped `/api/skills` fails). */
const HUB_PATHS = /^\/api\/(hub|health|projects|services|sandbox|datasets|assistant\/providers|skills\/marketplace)(\/|:|\?|$)/;

export function json(body: unknown, status = 200): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), { status });
}

export function apiError(status: number, message: string, code = "invalid_request"): Response {
  return json({ error: { code, message } }, status);
}

export interface Call {
  method: string;
  /** Path with query; project-scoped paths of the test project are shortened to `/api/<rest>`. */
  path: string;
  /** The path exactly as requested. */
  raw: string;
  body: unknown;
  /** The request's abort signal (streamed responses end when it fires). */
  signal?: AbortSignal;
}

type Handler = (call: Call) => Response | undefined;

/**
 * Stub `fetch` with a route handler; unhandled routes answer like FastAPI's 404.
 * Returns the recorded calls (method, path with query, parsed JSON body).
 *
 * Requests of the test project (`/api/projects/test/sql`) reach the handler as `/api/sql`,
 * so handlers stay short; an un-scoped project request (`/api/sql` sent as is) fails the
 * call, which keeps every test checking that pages use the project's paths.
 */
export function mockApi(handler: Handler): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const scoped = url.startsWith(`${SCOPED}/`) || url.startsWith(`${SCOPED}?`) || url === SCOPED;
      const path = scoped && url !== SCOPED && !url.startsWith(`${SCOPED}?`) ? `/api${url.slice(SCOPED.length)}` : url;
      const call: Call = {
        method: init?.method ?? "GET",
        path,
        raw: url,
        body: typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : undefined,
        signal: init?.signal ?? undefined,
      };
      calls.push(call);
      if (!scoped && !HUB_PATHS.test(url)) {
        return apiError(500, `test: un-scoped project request ${url}`, "unscoped_request");
      }
      return handler(call) ?? json({ detail: "Not Found" }, 404);
    }),
  );
  return calls;
}

function LocationProbe() {
  const location = useLocation();
  return (
    <output data-testid="location" hidden>
      {location.pathname}
      {location.search}
    </output>
  );
}

/** UI path of a page of the test project: `inProject("/sql")` → `/p/test/sql`. */
export function inProject(sub = ""): string {
  return `/p/${TEST_PROJECT}${sub}`;
}

/**
 * Render inside a data router (so `useBlocker` works), the test project and a fresh
 * query client (no retries). `ui` may hold its own `<Routes>` with absolute paths.
 */
export function renderApp(ui: ReactNode, path = "/", project: string | null = TEST_PROJECT) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const router = createMemoryRouter(
    [
      {
        path: "*",
        element: (
          <>
            <ProjectContext.Provider value={project}>{ui}</ProjectContext.Provider>
            <LocationProbe />
          </>
        ),
      },
    ],
    { initialEntries: [path] },
  );
  const result = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { ...result, router };
}
