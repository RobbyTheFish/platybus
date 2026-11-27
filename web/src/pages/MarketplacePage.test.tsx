import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { MarketplaceSkill } from "../api/skills";
import type { HubInfo } from "../api/types";
import { summary } from "../test/fixtures";
import { json, mockApi, renderApp } from "../test/utils";
import { MarketplacePage } from "./MarketplacePage";

function entry(name: string, over: Partial<MarketplaceSkill> = {}): MarketplaceSkill {
  return {
    name,
    title: name.replace(/-/g, " "),
    description: `${name} helps`,
    version: "1.0.0",
    tags: [],
    author: null,
    source: "bundled",
    plugin: "platybus-skills",
    installed: false,
    ...over,
  };
}

const hub: HubInfo = { name: "hub", title: "Hub", version: "1.0", single: false, default_project: "test", projects: 2, auth: false };

function serve() {
  const installed: Record<string, Set<string>> = { test: new Set(["sql-analyst"]), crm: new Set() };
  const catalog = [
    entry("sql-analyst", { tags: ["sql", "analysis"] }),
    entry("dashboard-builder", { tags: ["dashboards"], description: "Builds native dashboards" }),
    entry("data-quality", { tags: ["quality", "sql"] }),
    entry("churn-playbook", { source: "remote", plugin: null, author: "Acme", tags: ["analysis"] }),
  ];
  const calls = mockApi((call) => {
    if (call.path === "/api/hub") return json(hub);
    if (call.path === "/api/projects") return json([summary({ id: "test", title: "Test" }), summary({ id: "crm", title: "CRM" })]);
    const market = /^\/api\/skills\/marketplace(?:\?project=([^&]+))?$/.exec(call.path);
    if (market) {
      const project = market[1] ?? "";
      return json(catalog.map((s) => ({ ...s, installed: installed[project]?.has(s.name) ?? false })));
    }
    const install = /^\/api\/projects\/([^/]+)\/skills$/.exec(call.raw);
    if (install && call.method === "POST") {
      const project = install[1] ?? "";
      const name = (call.body as { name: string }).name;
      installed[project]?.add(name);
      return json({ ...entry(name), enabled: true, content: "" }, 201);
    }
    return undefined;
  });
  return calls;
}

describe("marketplace", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("lists skills with their source and installed state, filtered by search and tag", async () => {
    const calls = serve();
    renderApp(<MarketplacePage />, "/marketplace", null);

    const sql = await screen.findByRole("article", { name: "sql analyst" });
    expect(within(sql).getByRole("link", { name: /Installed in test/ })).toHaveAttribute("href", "/p/test/skills");
    expect(within(sql).getByText(/bundled · platybus-skills/)).toBeInTheDocument();
    const remote = screen.getByRole("article", { name: "churn playbook" });
    expect(within(remote).getByText("remote")).toBeInTheDocument();
    expect(within(remote).getByText("by Acme")).toBeInTheDocument();
    expect(calls.some((c) => c.raw === "/api/skills/marketplace?project=test")).toBe(true);

    await userEvent.type(screen.getByRole("searchbox", { name: "Search skills" }), "dashboards");
    expect(screen.getAllByRole("article").map((a) => a.getAttribute("aria-label"))).toEqual(["dashboard builder"]);
    await userEvent.clear(screen.getByRole("searchbox", { name: "Search skills" }));

    const tags = screen.getByRole("group", { name: "Filter by tag" });
    await userEvent.click(within(tags).getByRole("button", { name: "#sql" }));
    expect(within(tags).getByRole("button", { name: "#sql" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getAllByRole("article").map((a) => a.getAttribute("aria-label"))).toEqual(["sql analyst", "data quality"]);
    await userEvent.type(screen.getByRole("searchbox", { name: "Search skills" }), "zzz");
    expect(screen.getByText("No skill matches the filter.")).toBeInTheDocument();
  });

  it("installs a skill into the picked project", async () => {
    const calls = serve();
    renderApp(<MarketplacePage />, "/marketplace?project=test", null);
    const card = await screen.findByRole("article", { name: "dashboard builder" });
    expect(within(card).queryByText(/Installed in/)).not.toBeInTheDocument();

    await userEvent.click(within(card).getByRole("button", { name: /Install dashboard builder into project/ }));
    const dialog = screen.getByRole("dialog", { name: /Install “dashboard builder”/ });
    const select = within(dialog).getByLabelText("Project");
    expect(select).toHaveValue("test");
    await userEvent.selectOptions(select, "crm");
    await userEvent.click(within(dialog).getByRole("button", { name: "Install" }));

    expect(await screen.findByText(/Installed “dashboard builder” into crm/)).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")).toMatchObject({
      raw: "/api/projects/crm/skills",
      body: { name: "dashboard-builder" },
    });

    // the installed state follows the project picked on the page
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Project" }), "crm");
    await waitFor(() =>
      expect(within(screen.getByRole("article", { name: "dashboard builder" })).getByText(/Installed in crm/)).toBeInTheDocument(),
    );
    expect(screen.getByTestId("location")).toHaveTextContent("/marketplace?project=crm");
  });
});
