import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DashboardEntry, DashboardProvider, DashboardSummary } from "../api/types";
import { inProject, json, mockApi, renderApp } from "../test/utils";
import { DashboardsPage } from "./DashboardsPage";
import { FRAME_TIMEOUT_MS, WebviewDashboard } from "./WebviewDashboard";

const native: DashboardProvider = { name: "native", title: "Platybus", mode: "native", home_url: null, error: null };
const superset: DashboardProvider = {
  name: "superset",
  title: "Superset",
  mode: "webview",
  home_url: "http://bi.local:8088",
  error: null,
};
const redash: DashboardProvider = {
  name: "redash",
  title: "Redash",
  mode: "webview",
  home_url: null,
  error: "platybus.yml: plugins.settings.redash: invalid configuration\n  - url: Field required",
};

const sales: DashboardSummary = { id: "sales", title: "Sales", description: "Revenue", widget_count: 4, error: null };
const entries: DashboardEntry[] = [
  { id: "7", title: "KPIs", description: "Weekly numbers", url: "http://bi.local:8088/superset/dashboard/7/?standalone=1", widget_count: null, error: null },
  { id: "8", title: "Broken", description: null, url: null, widget_count: null, error: "HTTP 403 from Superset" },
  { id: "9", title: "Sneaky", description: null, url: "javascript:alert(1)", widget_count: null, error: null },
];

function server(providers: DashboardProvider[] | null = [native, redash, superset]) {
  return mockApi((call) => {
    if (call.path === "/api/dashboard-providers" && providers) return json(providers);
    if (call.path === "/api/dashboard-providers/superset/dashboards") return json(entries);
    if (call.path === "/api/dashboards") return json([sales]);
    return undefined;
  });
}

function renderAt(path: string) {
  return renderApp(
    <Routes>
      <Route path="/p/test/dashboards" element={<DashboardsPage />} />
      <Route path="/p/test/dashboards/:id" element={<div>native dashboard page</div>} />
      <Route path="/p/test/dashboards/p/:provider/:id" element={<WebviewDashboard />} />
      <Route path="/p/test/settings/plugins" element={<div>plugins page</div>} />
    </Routes>,
    inProject(path),
  );
}

describe("dashboards with providers", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("shows a provider switcher and the native list by default", async () => {
    server();
    renderAt("/dashboards");
    const tabs = await screen.findByRole("tablist", { name: "Dashboard provider" });
    expect(within(tabs).getAllByRole("tab").map((t) => t.textContent)).toEqual([
      "Platybus",
      "Redashweb viewNot configured",
      "Supersetweb view",
    ]);
    expect(within(tabs).getByRole("tab", { name: /Platybus/ })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("link", { name: /Sales/ })).toHaveAttribute("href", "/p/test/dashboards/sales");
  });

  it("remembers the selected provider in the URL and lists its dashboards", async () => {
    server();
    renderAt("/dashboards");
    await userEvent.click(await screen.findByRole("tab", { name: /Superset/ }));
    expect(screen.getByTestId("location")).toHaveTextContent("/p/test/dashboards?provider=superset");

    const link = await screen.findByRole("link", { name: /KPIs/ });
    expect(link).toHaveAttribute("href", "/p/test/dashboards/p/superset/7");
    expect(screen.getByText("Weekly numbers")).toBeInTheDocument();
    // entries with an error (or without a safe URL) show the message instead of a link
    expect(screen.getByText("HTTP 403 from Superset")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Broken/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Sneaky/ })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "http://bi.local:8088/" })).toHaveAttribute("target", "_blank");
  });

  it("opens the provider from the URL", async () => {
    server();
    renderAt("/dashboards?provider=superset");
    expect(await screen.findByRole("tab", { name: /Superset/ })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("link", { name: /KPIs/ })).toBeInTheDocument();
  });

  it("offers to configure a provider that is listed with an error", async () => {
    const calls = server();
    renderAt("/dashboards?provider=redash");
    expect(await screen.findByText("Redash is not configured")).toBeInTheDocument();
    expect(screen.getByText(/url: Field required/)).toBeInTheDocument();
    const cta = screen.getByRole("link", { name: /Configure Redash/ });
    expect(cta).toHaveAttribute("href", "/p/test/settings/plugins?configure=redash");
    // its dashboards are not requested (the server would answer 404)
    expect(calls.some((c) => c.path.includes("/redash/dashboards"))).toBe(false);
    await userEvent.click(cta);
    expect(await screen.findByText("plugins page")).toBeInTheDocument();
  });

  it("falls back to the native list on a server without the providers API", async () => {
    server(null);
    renderAt("/dashboards");
    expect(await screen.findByRole("link", { name: /Sales/ })).toBeInTheDocument();
    expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
  });

  it("explains a missing native plugin instead of failing", async () => {
    mockApi((call) => (call.path === "/api/dashboard-providers" ? json([native]) : undefined));
    renderAt("/dashboards");
    expect(await screen.findByText("Native dashboards are not installed")).toBeInTheDocument();
  });

  it("points to Plugins when no provider is enabled", async () => {
    server([]);
    renderAt("/dashboards");
    expect(await screen.findByText("No dashboard provider is enabled")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open plugins/ })).toHaveAttribute("href", "/p/test/settings/plugins");
  });
});

describe("web-view dashboard", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("embeds the dashboard in a sandboxed iframe with a toolbar and a fallback link", async () => {
    server();
    renderAt("/dashboards/p/superset/7");
    const frame = (await screen.findByTitle("KPIs")) as HTMLIFrameElement;
    expect(frame.tagName).toBe("IFRAME");
    expect(frame).toHaveAttribute("src", "http://bi.local:8088/superset/dashboard/7/?standalone=1");
    expect(frame).toHaveAttribute("sandbox", "allow-scripts allow-same-origin allow-forms allow-popups allow-downloads");
    expect(frame).toHaveAttribute("referrerpolicy", "no-referrer");

    expect(screen.getByRole("heading", { name: "KPIs" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Superset/ })).toHaveAttribute("href", "/p/test/dashboards?provider=superset");
    for (const link of screen.getAllByRole("link", { name: /Open in (a )?new tab/ })) {
      expect(link).toHaveAttribute("href", frame.src);
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    }
    // the fallback hint is visible before and after the frame loads
    expect(screen.getAllByRole("link", { name: /Open in (a )?new tab/ })).toHaveLength(2);
    fireEvent.load(frame);
    expect(screen.getByRole("note")).toHaveTextContent(/forbids embedding or needs a sign-in/);
  });

  it("warns when the frame does not load in time", async () => {
    server();
    renderAt("/dashboards/p/superset/7");
    await screen.findByTitle("KPIs");
    vi.useFakeTimers();
    // restart the timer under fake timers
    fireEvent.click(screen.getByRole("button", { name: /Reload/ }));
    act(() => {
      vi.advanceTimersByTime(FRAME_TIMEOUT_MS + 10);
    });
    expect(screen.getByRole("alert")).toHaveTextContent(/X-Frame-Options \/ CSP frame-ancestors/);
    expect(within(screen.getByRole("alert")).getByRole("link", { name: "Open in a new tab" })).toBeInTheDocument();
  });

  it("reloads the frame", async () => {
    server();
    renderAt("/dashboards/p/superset/7");
    const before = await screen.findByTitle("KPIs");
    await userEvent.click(screen.getByRole("button", { name: /Reload/ }));
    await waitFor(() => expect(screen.getByTitle("KPIs")).not.toBe(before));
  });

  it("shows the entry's error, refuses unsafe URLs and handles unknown ids", async () => {
    server();
    const first = renderAt("/dashboards/p/superset/8");
    expect(await screen.findByText("HTTP 403 from Superset")).toBeInTheDocument();
    expect(document.querySelector("iframe")).toBeNull();
    first.unmount();

    const second = renderAt("/dashboards/p/superset/9");
    expect(await screen.findByText(/no valid http\(s\) URL/)).toBeInTheDocument();
    expect(document.querySelector("iframe")).toBeNull();
    second.unmount();

    renderAt("/dashboards/p/superset/404");
    expect(await screen.findByText("Dashboard not found")).toBeInTheDocument();
  });

  it("links to the settings when the provider is not configured", async () => {
    server();
    renderAt("/dashboards/p/redash/1");
    expect(await screen.findByText("Redash is not configured")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Configure Redash/ })).toHaveAttribute("href", "/p/test/settings/plugins?configure=redash");
  });
});
