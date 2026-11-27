import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ProjectCreated } from "../api/types";
import { catalog, detail, duckdb, fileConnector, store } from "../test/fixtures";
import { apiError, json, mockApi, renderApp } from "../test/utils";
import { ApiError } from "../api/client";
import type { Connector, ServiceCatalog, StoreType } from "../api/types";
import { DRAFT_KEY, EMPTY_STATE, errorStep, loadDraft, publicState, saveDraft, suggestId, validateProjectId } from "../wizard/model";
import { CreateProjectPage } from "./CreateProjectPage";

function created(): ProjectCreated {
  return {
    project: detail({ id: "my-shop", title: "My Shop", stores: [store({ name: "wh", type: "duckdb", title: "DuckDB" })] }),
    warnings: [],
    store_check: { name: "wh", ok: true, message: "duckdb store reachable", latency_ms: 4 },
    source_checks: [{ name: "files", ok: false, message: "directory does not exist", latency_ms: 1, details: {} }],
    dataset: null,
    dataset_error: "unknown dataset",
  };
}

function renderWizard() {
  return renderApp(
    <Routes>
      <Route path="/new" element={<CreateProjectPage />} />
    </Routes>,
    "/new",
    null,
  );
}

const next = () => userEvent.click(screen.getByRole("button", { name: /Next/ }));

describe("create-project wizard", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("walks basics → store → transform → ingestion → review and creates the project", async () => {
    const calls = mockApi((call) => {
      if (call.path === "/api/services") return json(catalog);
      if (call.path === "/api/projects" && call.method === "POST") return json(created(), 201);
      return undefined;
    });
    renderWizard();

    // basics: the id follows the title until it is edited
    await userEvent.type(await screen.findByLabelText("Project name"), "My Shop");
    expect(screen.getByLabelText(/^Project id/)).toHaveValue("my-shop");
    await userEvent.click(screen.getByRole("radio", { name: /Demo pipeline/ }));
    await userEvent.click(screen.getByRole("button", { name: "Add label" }));
    await userEvent.type(screen.getByLabelText("Label 1 key"), "env");
    await userEvent.type(screen.getByLabelText("Label 1 value"), "dev");
    await next();

    // store: a zero-config type is preselected; switch to the warehouse
    expect(screen.getByRole("radio", { name: /DuckLake/ })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(screen.getByRole("radio", { name: /DuckDB/ }));
    expect(screen.getByText("No snapshots")).toBeInTheDocument();
    const name = screen.getByLabelText(/^Store name/);
    await userEvent.clear(name);
    await userEvent.type(name, "wh");
    await next();

    // transform: dbt is not supported by DuckDB stores
    const dbt = screen.getByRole("radio", { name: /dbt/ });
    expect(dbt).toBeDisabled();
    expect(dbt).toHaveTextContent(/Not supported by DuckDB stores/);
    expect(screen.getByRole("radio", { name: /SQL models/ })).toHaveAttribute("aria-checked", "true");
    await next();

    // ingestion: a source and a sample dataset
    await userEvent.click(screen.getByRole("button", { name: "Add source" }));
    await userEvent.click(screen.getByRole("button", { name: /Local files/ }));
    await next();
    expect(screen.getByText("Path is required.")).toBeInTheDocument(); // stays on the step
    await userEvent.type(screen.getByLabelText(/^Path/), "/data");
    await userEvent.selectOptions(screen.getByLabelText(/Load a sample dataset/), "shop");
    await userEvent.type(screen.getByLabelText(/^Rows/), "50");
    await next();

    // review → create
    const review = screen.getByText("Template: Demo pipeline").closest("dl") as HTMLElement;
    expect(within(review).getByText("wh")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Create project/ }));

    expect(await screen.findByText(/is not reachable yet/)).toBeInTheDocument();
    expect(screen.getByText("The sample data did not load")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open the project/ })).toHaveAttribute("href", "/p/my-shop");
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      id: "my-shop",
      title: "My Shop",
      description: null,
      labels: { env: "dev" },
      template: "demo",
      store: { name: "wh", type: "duckdb", settings: { read_only: false }, sandbox: false },
      transform: "sql",
      sources: [{ name: "file", connector: "file", values: { path: "/data" }, description: null, sandbox: false }],
      dataset: { name: "shop", schema: null, options: { rows: 50 } },
    });
  });

  it("shows a server error on the step it belongs to, with field errors", async () => {
    mockApi((call) => {
      if (call.path === "/api/services") return json(catalog);
      if (call.path === "/api/projects" && call.method === "POST") {
        return apiError(400, "store lake: invalid configuration\n  - storage: bad URL", "config_error");
      }
      return undefined;
    });
    renderWizard();
    await userEvent.type(await screen.findByLabelText("Project name"), "Shop");
    await next();
    await next();
    await next();
    await next();
    await userEvent.click(screen.getByRole("button", { name: /Create project/ }));
    // back on the store step, the message under the field
    expect(await screen.findByText("bad URL")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Store/, current: "step" })).toBeInTheDocument();
    expect(screen.getByText("The project was not created")).toBeInTheDocument();
  });

  it("keeps the state when going back and validates the id", async () => {
    mockApi((call) => (call.path === "/api/services" ? json(catalog) : undefined));
    renderWizard();
    const id = await screen.findByLabelText(/^Project id/);
    await userEvent.type(id, "9x");
    await next();
    expect(screen.getByText("At least 3 characters.")).toBeInTheDocument();
    await userEvent.clear(id);
    await userEvent.type(id, "abc");
    await next();
    await userEvent.click(screen.getByRole("button", { name: /Back/ }));
    expect(screen.getByLabelText(/^Project id/)).toHaveValue("abc");
  });
  it("restores the draft after a reload, without secrets, and clears it on Cancel", async () => {
    mockApi((call) => (call.path === "/api/services" ? json(catalog) : undefined));
    const first = renderWizard();
    await userEvent.type(await screen.findByLabelText("Project name"), "Kept Shop");
    await userEvent.type(screen.getByLabelText("Description"), "survives a reload");
    await next();
    expect(sessionStorage.getItem(DRAFT_KEY)).toContain("kept-shop");
    first.unmount();

    // a reload of the page
    renderApp(
      <Routes>
        <Route path="/new" element={<CreateProjectPage />} />
      </Routes>,
      "/new?step=basics",
      null,
    );
    expect(await screen.findByText("Your draft was restored")).toBeInTheDocument();
    expect(screen.getByLabelText(/^Project id/)).toHaveValue("kept-shop");
    expect(screen.getByLabelText("Description")).toHaveValue("survives a reload");

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(sessionStorage.getItem(DRAFT_KEY)).toBeNull();
  });

  it("clears the draft after the project is created", async () => {
    mockApi((call) => {
      if (call.path === "/api/services") return json(catalog);
      if (call.path === "/api/projects" && call.method === "POST") return json(created(), 201);
      return undefined;
    });
    renderWizard();
    await userEvent.type(await screen.findByLabelText("Project name"), "Shop");
    expect(sessionStorage.getItem(DRAFT_KEY)).not.toBeNull();
    for (let i = 0; i < 4; i += 1) await next();
    await userEvent.click(screen.getByRole("button", { name: /Create project/ }));
    expect(await screen.findByRole("heading", { name: "Project created" })).toBeInTheDocument();
    expect(sessionStorage.getItem(DRAFT_KEY)).toBeNull();
  });

  it("starts over from a restored draft", async () => {
    mockApi((call) => (call.path === "/api/services" ? json(catalog) : undefined));
    saveDraft({ ...EMPTY_STATE, title: "Old", id: "old-one" }, catalog);
    renderWizard();
    expect(await screen.findByLabelText(/^Project id/)).toHaveValue("old-one");
    await userEvent.click(screen.getByRole("button", { name: "Start over" }));
    expect(screen.getByLabelText(/^Project id/)).toHaveValue("");
    expect(screen.queryByText("Your draft was restored")).not.toBeInTheDocument();
  });
});

describe("wizard draft", () => {
  const vault: StoreType = {
    key: "vault",
    title: "Vault",
    category: "warehouse",
    description: "",
    capabilities: duckdb.capabilities,
    settings_schema: {
      type: "object",
      properties: {
        host: { type: "string" },
        password: { type: "string" },
        users: {
          type: "array",
          items: { type: "object", properties: { name: { type: "string" }, api_key: { type: "string" } } },
        },
      },
    },
    transforms: null,
    zero_config: false,
    sandbox: null,
  };
  const pg: Connector = {
    ...fileConnector,
    key: "pg",
    fields: [
      { ...fileConnector.fields[0]!, name: "host", label: "Host" },
      { ...fileConnector.fields[0]!, name: "pass", label: "Pass", kind: "password" },
      { ...fileConnector.fields[0]!, name: "dsn", label: "DSN", secret: true },
    ],
  };
  const cat: ServiceCatalog = { ...catalog, stores: [...catalog.stores, vault], connectors: [fileConnector, pg] };
  const state = {
    ...EMPTY_STATE,
    id: "abc",
    store: {
      type: "vault",
      name: "wh",
      sandbox: false,
      settings: { host: "db", password: "hunter2", users: [{ name: "ann", api_key: "k-123" }] },
    },
    sources: [{ uid: 7, name: "pg", connector: "pg", description: "", sandbox: false, values: { host: "h", pass: "p4ss", dsn: "postgres://u:pw@h/db" } }],
  };

  it("never stores secrets", () => {
    saveDraft(state, cat);
    const raw = sessionStorage.getItem(DRAFT_KEY) ?? "";
    for (const secret of ["hunter2", "k-123", "p4ss", "pw@h"]) expect(raw).not.toContain(secret);
    const clean = publicState(state, cat);
    expect(clean.store?.settings).toEqual({ host: "db", users: [{ name: "ann" }] });
    expect(clean.sources[0]?.values).toEqual({ host: "h" });
  });

  it("restores what is still installed and ignores broken or blocked storage", () => {
    saveDraft(state, cat);
    const back = loadDraft(cat);
    expect(back?.id).toBe("abc");
    expect(back?.sources[0]?.uid).toBe(7);
    // the plugin is gone: its store and sources are dropped
    const gone = loadDraft(catalog);
    expect(gone?.store).toBeNull();
    expect(gone?.sources).toEqual([]);

    sessionStorage.setItem(DRAFT_KEY, "{not json");
    expect(loadDraft(cat)).toBeNull();

    const spy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("SecurityError");
    });
    expect(loadDraft(cat)).toBeNull();
    spy.mockRestore();
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });
    expect(() => saveDraft(state, cat)).not.toThrow();
    set.mockRestore();
  });
});

describe("wizard model", () => {
  it("suggests and validates ids like the server", () => {
    expect(suggestId("Café Analytics 2026!")).toBe("cafe-analytics-2026");
    expect(suggestId("42 x")).toBe("x-project");
    expect(validateProjectId("ab")).toMatch(/3/);
    expect(validateProjectId("a-b-")).toMatch(/hyphen/);
    expect(validateProjectId("my_shop")).toMatch(/lowercase/);
    expect(validateProjectId("my-shop")).toBeNull();
  });

  it("maps server errors to steps", () => {
    const e = (code: string, message: string) => new ApiError(400, code, message);
    expect(errorStep(e("already_exists", "project 'x' already exists"))).toBe("basics");
    expect(errorStep(e("validation_error", "id: String should match"))).toBe("basics");
    expect(errorStep(e("catalog_error", "cannot attach lake catalog"))).toBe("store");
    expect(errorStep(e("not_found", "unknown store type 'x'"))).toBe("store");
    expect(errorStep(e("invalid_request", "transform engine 'dbt' does not support this store type"))).toBe("transform");
    expect(errorStep(e("not_found", "unknown connector 'x'"))).toBe("ingestion");
    expect(errorStep(e("validation_error", "sources.0.name: bad"))).toBe("ingestion");
    expect(errorStep(e("not_found", "unknown dataset 'x'"))).toBe("ingestion");
    expect(errorStep(e("internal_error", "boom"))).toBe("review");
  });
});
