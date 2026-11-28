import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, Outlet, RouterProvider, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { routes } from "./routes";
import type { HubInfo } from "./api/types";
import { detail, store, summary } from "./test/fixtures";
import { json } from "./test/utils";
import { ThemeProvider } from "./theme/ThemeProvider";

function hub(overrides: Partial<HubInfo> = {}): HubInfo {
  return { name: "hub", title: "Hub", version: "1.0", single: false, default_project: null, projects: 2, auth: false, ...overrides };
}

const projects = [
  summary({ id: "shop", title: "Shop", store: { name: "lake", type: "ducklake" } }),
  summary({ id: "crm", title: "CRM", store: { name: "wh", type: "duckdb" }, labels: { team: "sales" } }),
];

function Where() {
  const location = useLocation();
  return <output data-testid="where">{location.pathname}</output>;
}

/** Real routes and a fetch stub that records every URL. */
function renderAt(path: string, info: HubInfo = hub()) {
  const urls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      urls.push(url);
      if (url === "/api/hub") return json(info);
      if (url === "/api/projects") return json(projects);
      if (url === "/api/services") return json({ stores: [], transforms: [], connectors: [], dashboards: [], datasets: [], templates: [], examples: [] });
      const one = /^\/api\/projects\/([a-z-]+)$/.exec(url);
      if (one) {
        const id = one[1] ?? "";
        if (id === "ghost") return json({ error: { code: "not_found", message: "project 'ghost' does not exist" } }, 404);
        return json(detail({ id, title: id.toUpperCase(), stores: [store()] }));
      }
      if (/^\/api\/projects\/[a-z-]+\/connections$/.test(url)) return json([]);
      if (/^\/api\/projects\/[a-z-]+\/connectors$/.test(url)) return json([]);
      return json({ detail: "Not Found" }, 404);
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [
      {
        id: "test-root",
        element: (
          <>
            <Outlet />
            <Where />
          </>
        ),
        children: routes,
      },
    ],
    { initialEntries: [path] },
  );
  render(
    <ThemeProvider>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </ThemeProvider>,
  );
  return urls;
}

describe("app routes", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("scopes every request of a project page to that project, and switches cleanly", async () => {
    const urls = renderAt("/p/shop/sources");
    expect(await screen.findByRole("heading", { name: "Sources" })).toBeInTheDocument();
    await waitFor(() => expect(urls).toContain("/api/projects/shop/connections"));

    // the picker lists projects with their store type and switches
    await userEvent.click(screen.getByRole("button", { name: /Switch project/ }));
    const list = screen.getByRole("listbox", { name: "Projects" });
    expect(within(list).getByText("duckdb")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Search projects"), "sales");
    expect(within(list).queryByText("Shop")).not.toBeInTheDocument();
    await userEvent.click(within(list).getByRole("link", { name: /CRM/ }));
    expect(screen.getByTestId("where")).toHaveTextContent("/p/crm");
    await waitFor(() => expect(urls).toContain("/api/projects/crm"));

    // nothing outside /api/projects/{id}/... for project data
    const projectData = urls.filter((u) => /connections|connectors|pipelines|catalog|stores|models|runs/.test(u));
    expect(projectData.every((u) => /^\/api\/projects\/(shop|crm)\//.test(u))).toBe(true);
    // the side navigation points into the current project
    const nav = screen.getByRole("navigation", { name: "Project" });
    expect(within(nav).getByRole("link", { name: "Ingestion jobs" })).toHaveAttribute("href", "/p/crm/ingestion");
  });

  it("names every link and button of the console, icon-only ones included", async () => {
    renderAt("/p/shop/sources");
    expect(await screen.findByRole("heading", { name: "Sources" })).toBeInTheDocument();
    const topbar = document.querySelector<HTMLElement>(".topbar") as HTMLElement;
    for (const name of ["Projects", "Sandbox", "Services"]) {
      expect(within(topbar).getByRole("link", { name })).toHaveAttribute("title", name);
    }
    expect(within(topbar).getByRole("link", { name: "Platybus home" })).toBeInTheDocument();
    const controls = [...screen.getAllByRole("link"), ...screen.getAllByRole("button")];
    expect(controls.length).toBeGreaterThan(10);
    for (const control of controls) expect(control).toHaveAccessibleName();
  });

  it("keeps the navigation on hub pages and collapses it with the menu button", async () => {
    // regression: on hub pages (Marketplace, Sandbox, ...) the sidebar vanished and the
    // menu button did nothing on wide screens
    window.localStorage.removeItem("platybus.navCollapsed");
    renderAt("/marketplace");
    const sidebar = await screen.findByRole("complementary", { name: "Main navigation" });
    expect(within(sidebar).getByRole("link", { name: "Marketplace" })).toBeInTheDocument();
    expect(within(sidebar).getByRole("link", { name: "Projects" })).toBeInTheDocument();

    const shell = sidebar.closest(".shell");
    const button = screen.getByRole("button", { name: "Hide navigation" });
    expect(button).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(button);
    expect(shell).toHaveClass("nav-collapsed");
    expect(window.localStorage.getItem("platybus.navCollapsed")).toBe("1");
    await userEvent.click(screen.getByRole("button", { name: "Show navigation" }));
    expect(shell).not.toHaveClass("nav-collapsed");
    expect(window.localStorage.getItem("platybus.navCollapsed")).toBe("0");
  });

  it("opens the navigation as a drawer on phones", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query.includes("max-width"),
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    renderAt("/sandbox");
    const sidebar = await screen.findByRole("complementary", { name: "Main navigation" });
    const shell = sidebar.closest(".shell");
    await userEvent.click(screen.getByRole("button", { name: "Open menu" }));
    expect(shell).toHaveClass("menu-open");
    expect(shell).not.toHaveClass("nav-collapsed");
    await userEvent.keyboard("{Escape}");
    expect(shell).not.toHaveClass("menu-open");
  });

  it("explains an unknown project", async () => {
    renderAt("/p/ghost/sql");
    expect(await screen.findByText(/There is no project “ghost”/)).toBeInTheDocument();
  });

  it("serves the one project directly in single mode: no picker, no creation", async () => {
    renderAt("/", hub({ single: true, default_project: "solo", projects: 1 }));
    await waitFor(() => expect(screen.getByTestId("where")).toHaveTextContent("/p/solo"));
    expect(screen.queryByRole("button", { name: /Switch project/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Projects" })).not.toBeInTheDocument();
  });

  it("refuses the create page in single mode and redirects old addresses", async () => {
    renderAt("/new", hub({ single: true, default_project: "solo" }));
    expect(await screen.findByText(/runs one project directly/)).toBeInTheDocument();
  });

  it("sends addresses of the single-project UI to the default project", async () => {
    renderAt("/connections", hub({ default_project: "shop" }));
    await waitFor(() => expect(screen.getByTestId("where")).toHaveTextContent("/p/shop/sources"));
  });
});
