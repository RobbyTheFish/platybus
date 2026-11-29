import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { PluginInfo, PluginSelection } from "../api/types";
import { apiError, json, mockApi, renderApp } from "../test/utils";
import { PluginsPage } from "./PluginsPage";

function plugin(over: Partial<PluginInfo> & Pick<PluginInfo, "name" | "kind">): PluginInfo {
  return {
    title: over.name,
    description: `${over.name} description`,
    package: `platybus-${over.name}`,
    version: "0.1.0",
    error: null,
    active: true,
    configured: true,
    settings: {},
    settings_schema: null,
    settings_error: null,
    ...over,
  };
}

const supersetSchema = {
  type: "object",
  properties: {
    url: { type: "string", description: "Base URL of the tool." },
    password: { anyOf: [{ type: "string" }, { type: "null" }], default: null },
  },
  required: ["url"],
};

function server(initial: { plugins?: PluginInfo[]; selection?: PluginSelection } = {}) {
  let plugins = initial.plugins ?? [
    plugin({ name: "postgres", kind: "connector", title: "PostgreSQL" }),
    plugin({ name: "sql", kind: "transform", title: "SQL models" }),
    plugin({ name: "dbt", kind: "transform", title: "dbt", active: false }),
    plugin({ name: "native", kind: "dashboards", title: "Platybus dashboards" }),
    plugin({
      name: "superset",
      kind: "dashboards",
      title: "Apache Superset",
      active: false,
      configured: false,
      settings_schema: supersetSchema,
      settings_error: "not configured yet",
      settings_sandbox: {
        services: ["superset"],
        settings: { url: "http://127.0.0.1:18088", username: "platybus", password: "platybus-sandbox" },
      },
    }),
    plugin({ name: "redash", kind: "dashboards", title: "Redash", active: false }),
    plugin({ name: "broken", kind: null, title: "", active: false, error: "ImportError: no module named kafka" }),
  ];
  let selection: PluginSelection = initial.selection ?? { transform: "sql", dashboards: ["native", "superset"] };
  const calls = mockApi((call) => {
    if (call.path === "/api/plugins") return json(plugins);
    if (call.path === "/api/plugin-selection" && call.method === "GET") return json(selection);
    if (call.path === "/api/plugin-selection" && call.method === "PUT") {
      const body = call.body as PluginSelection;
      if (body.transform === "dbt" && body.dashboards === undefined && failTransform.current) {
        return apiError(400, "dbt is not installed in this environment");
      }
      selection = { ...selection, ...body };
      plugins = plugins.map((p) => (p.kind === "transform" ? { ...p, active: p.name === selection.transform } : p));
      return json(selection);
    }
    if (call.path === "/api/plugins/superset/settings" && call.method === "PUT") {
      const settings = (call.body as { settings: Record<string, string> }).settings;
      if (!settings.url?.startsWith("http")) {
        return apiError(400, "plugins.settings.superset: invalid configuration\n  - url: must be an http(s) URL");
      }
      const saved = plugin({
        name: "superset",
        kind: "dashboards",
        title: "Apache Superset",
        settings: { ...settings, password: settings.password ? "***" : undefined },
        settings_schema: supersetSchema,
      });
      plugins = plugins.map((p) => (p.name === "superset" ? saved : p));
      return json(saved);
    }
    return undefined;
  });
  const failTransform = { current: false };
  return { calls, failTransform };
}

const card = async (name: string) => (await screen.findByRole("article", { name })) as HTMLElement;

describe("plugins page", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("groups plugins by kind with package, version and state badges", async () => {
    server();
    renderApp(<PluginsPage />, "/plugins");

    const connectors = await screen.findByRole("region", { name: "Connectors" });
    expect(within(connectors).getByText("PostgreSQL")).toBeInTheDocument();
    expect(within(connectors).getByText("platybus-postgres 0.1.0")).toBeInTheDocument();
    expect(within(connectors).getByText("active")).toBeInTheDocument();

    const transforms = screen.getByRole("region", { name: "Transform engines" });
    expect(within(await card("dbt")).getByText("installed")).toBeInTheDocument();
    expect(within(transforms).getAllByRole("radio")).toHaveLength(2);

    expect(within(await card("Apache Superset")).getByText("not configured")).toBeInTheDocument();

    const failed = screen.getByRole("region", { name: "Failed to load" });
    expect(within(failed).getByText("failed")).toBeInTheDocument();
    expect(within(failed).getByText("ImportError: no module named kafka")).toBeInTheDocument();
  });

  it("switches the transform engine after confirmation", async () => {
    const { calls } = server();
    renderApp(<PluginsPage />, "/plugins");
    const sql = await screen.findByRole("radio", { name: /Use SQL models/ });
    const dbt = screen.getByRole("radio", { name: /Use dbt/ });
    await waitFor(() => expect(sql).toBeChecked());

    await userEvent.click(dbt);
    const dialog = await screen.findByRole("dialog", { name: "Switch transform engine" });
    expect(dialog).toHaveTextContent(/applies to the next pipeline runs/);
    // nothing changes until confirmed; cancelling keeps the current engine
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(sql).toBeChecked();

    await userEvent.click(dbt);
    await userEvent.click(
      within(await screen.findByRole("dialog", { name: "Switch transform engine" })).getByRole("button", {
        name: "Use dbt",
      }),
    );
    await waitFor(() => expect(screen.getByRole("radio", { name: /Use dbt/ })).toBeChecked());
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ transform: "dbt" });
    expect(screen.queryByRole("dialog", { name: "Switch transform engine" })).not.toBeInTheDocument();
  });

  it("keeps the dialog open with the server message when the switch fails", async () => {
    const { failTransform } = server();
    failTransform.current = true;
    renderApp(<PluginsPage />, "/plugins");
    await userEvent.click(await screen.findByRole("radio", { name: /Use dbt/ }));
    const dialog = await screen.findByRole("dialog", { name: "Switch transform engine" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Use dbt" }));
    expect(await within(dialog).findByText("dbt is not installed in this environment")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Use SQL models/ })).toBeChecked();
  });

  it("enables, disables and reorders dashboard providers", async () => {
    const { calls } = server();
    renderApp(<PluginsPage />, "/plugins");
    const native = await screen.findByRole("checkbox", { name: "Enable Platybus dashboards" });
    const superset = screen.getByRole("checkbox", { name: "Enable Apache Superset" });
    const redash = screen.getByRole("checkbox", { name: "Enable Redash" });
    await waitFor(() => expect(superset).toBeChecked());
    expect(native).toBeChecked();
    expect(redash).not.toBeChecked();
    const puts = () => calls.filter((c) => c.method === "PUT").map((c) => c.body);

    await userEvent.click(redash);
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "Enable Redash" })).toBeChecked());
    expect(puts().at(-1)).toEqual({ dashboards: ["native", "superset", "redash"] });

    await userEvent.click(screen.getByRole("button", { name: "Move Redash up" }));
    await waitFor(() => expect(puts().at(-1)).toEqual({ dashboards: ["native", "redash", "superset"] }));
    // the cards follow the saved order
    await waitFor(() => {
      const region = screen.getByRole("region", { name: "Dashboards" });
      expect(within(region).getAllByRole("article").map((a) => a.getAttribute("aria-label"))).toEqual([
        "Platybus dashboards",
        "Redash",
        "Apache Superset",
      ]);
    });
    expect(screen.getByRole("button", { name: "Move Platybus dashboards up" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move Apache Superset down" })).toBeDisabled();

    await userEvent.click(screen.getByRole("checkbox", { name: "Enable Platybus dashboards" }));
    await waitFor(() => expect(puts().at(-1)).toEqual({ dashboards: ["redash", "superset"] }));
  });

  it("does not let the last dashboard provider be disabled", async () => {
    server({ selection: { transform: "sql", dashboards: ["native"] } });
    renderApp(<PluginsPage />, "/plugins");
    const native = await screen.findByRole("checkbox", { name: "Enable Platybus dashboards" });
    await waitFor(() => expect(native).toBeDisabled());
    expect(native).toBeChecked();
    expect(native).toHaveAttribute("title", "At least one dashboard provider stays enabled");
  });

  it("treats a null dashboards selection as every installed provider", async () => {
    server({ selection: { transform: "sql", dashboards: null } });
    renderApp(<PluginsPage />, "/plugins");
    await waitFor(() => expect(screen.getAllByRole("checkbox", { checked: true })).toHaveLength(3));
  });

  it("opens the settings form from a link, shows server errors inline and saves", async () => {
    const { calls } = server();
    renderApp(<PluginsPage />, "/plugins?configure=superset");
    const superset = await card("Apache Superset");
    const url = await within(superset).findByLabelText(/^URL/);
    expect(within(superset).getByRole("button", { name: "Configure Apache Superset" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );

    await userEvent.type(url, "nope");
    await userEvent.type(within(superset).getByLabelText("Password"), "hunter2!");
    await userEvent.click(within(superset).getByRole("button", { name: "Save settings" }));
    expect(await within(superset).findByText("must be an http(s) URL")).toBeInTheDocument();

    await userEvent.clear(within(superset).getByLabelText(/^URL/));
    await userEvent.type(within(superset).getByLabelText(/^URL/), "http://localhost:8088");
    await userEvent.click(within(superset).getByRole("button", { name: "Save settings" }));
    expect(await within(superset).findByText("Saved")).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "PUT").at(-1)?.body).toEqual({
      settings: { url: "http://localhost:8088", password: "hunter2!" },
    });
    // the form restarts from the stored settings: the secret is gone from the screen
    await waitFor(() => expect(within(superset).getByLabelText("Password")).toHaveValue(""));
    expect(within(superset).getByLabelText(/^URL/)).toHaveValue("http://localhost:8088");
    expect(document.body.innerHTML).not.toContain("hunter2!");
    expect(within(superset).queryByText("not configured")).not.toBeInTheDocument();
  });

  it("points a plugin at its sandbox service in one click", async () => {
    const { calls } = server();
    renderApp(<PluginsPage />, "/plugins?configure=superset");
    const superset = await card("Apache Superset");
    expect(within(superset).getByRole("link", { name: "sandbox" })).toHaveAttribute("href", "/sandbox");
    await userEvent.click(await within(superset).findByRole("button", { name: /Use sandbox/ }));
    await waitFor(() =>
      expect(calls.filter((c) => c.method === "PUT").at(-1)?.body).toEqual({
        settings: { url: "http://127.0.0.1:18088", username: "platybus", password: "platybus-sandbox" },
      }),
    );
    expect(await within(superset).findByLabelText(/^URL/)).toHaveValue("http://127.0.0.1:18088");
  });

  it("explains how to install plugins when none are present, and when the API is missing", async () => {
    mockApi((call) => (call.path === "/api/plugins" ? json([]) : undefined));
    const first = renderApp(<PluginsPage />, "/plugins");
    expect(await screen.findByText("No plugins installed")).toBeInTheDocument();
    first.unmount();

    mockApi(() => undefined);
    renderApp(<PluginsPage />, "/plugins");
    expect(await screen.findByText(/Plugins are not available on this server/)).toBeInTheDocument();
  });
});
