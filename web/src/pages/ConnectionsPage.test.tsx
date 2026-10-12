import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ConnectionCreated, ConnectionSummary, Connector } from "../api/types";
import { apiError, json, mockApi, renderApp, type Call } from "../test/utils";
import { ConnectionsPage } from "./ConnectionsPage";

const SECRET = "hunter2!";

const postgres: Connector = {
  key: "postgres",
  plugin: "postgres",
  title: "PostgreSQL",
  description: "Attach PostgreSQL databases read-only.",
  schemes: ["postgres", "postgresql"],
  strategy: "attach",
  fields: [
    { name: "host", label: "Host", kind: "text", required: true, default: null, placeholder: null, help: null, options: [], secret: false },
    { name: "port", label: "Port", kind: "number", required: false, default: "5432", placeholder: null, help: null, options: [], secret: false },
    { name: "database", label: "Database", kind: "text", required: true, default: null, placeholder: null, help: null, options: [], secret: false },
    { name: "password", label: "Password", kind: "password", required: false, default: null, placeholder: null, help: null, options: [], secret: true },
  ],
};
const file: Connector = {
  key: "file",
  plugin: "files",
  title: "Local files",
  description: "A folder or file on the server's disk.",
  schemes: ["file"],
  strategy: "attach",
  fields: [
    { name: "path", label: "Path", kind: "text", required: true, default: null, placeholder: null, help: null, options: [], secret: false },
    { name: "format", label: "File format", kind: "select", required: false, default: null, placeholder: null, help: null, options: ["csv", "parquet"], secret: false },
  ],
};

const shop: ConnectionSummary = {
  name: "shop",
  scheme: "postgres",
  url: "postgres://bob:***@db:5432/shop",
  description: "Orders DB",
  strategy: "attach",
};

function created(connection: ConnectionSummary, extra: Partial<ConnectionCreated> = {}): ConnectionCreated {
  return {
    connection,
    replaced: false,
    warnings: [],
    check: { name: connection.name, ok: true, message: "connected", latency_ms: 12, details: { version: "16.2" } },
    ...extra,
  };
}

/** A tiny in-memory connections API. */
function server(options: {
  connections?: ConnectionSummary[];
  connectors?: Connector[];
  onCreate?: (call: Call, list: ConnectionSummary[]) => Response;
}) {
  const list = [...(options.connections ?? [])];
  const calls = mockApi((call) => {
    if (call.path === "/api/connectors") return json(options.connectors ?? [postgres, file]);
    if (call.path === "/api/connections" && call.method === "GET") return json(list);
    if (call.path === "/api/connections" && call.method === "POST") {
      return options.onCreate?.(call, list) ?? apiError(500, "unexpected");
    }
    const one = /^\/api\/connections\/([a-z_0-9]+)$/.exec(call.path);
    if (one && call.method === "DELETE") {
      const index = list.findIndex((c) => c.name === one[1]);
      if (index < 0) return apiError(404, "not found", "not_found");
      list.splice(index, 1);
      return json(null, 204);
    }
    if (call.path.startsWith("/api/connections/shop/objects")) {
      const prefix = new URL(call.path, "http://x").searchParams.get("prefix") ?? "";
      const all = ["public.orders", "public.customers", "audit.log"];
      return json({ name: "shop", prefix, objects: all.filter((o) => o.startsWith(prefix)) });
    }
    return undefined;
  });
  return { calls, list };
}

function SqlProbe() {
  const state = useLocation().state as { sql?: string } | null;
  return <div>sql editor: {state?.sql}</div>;
}

function renderPage() {
  return renderApp(
    <Routes>
      <Route path="/connections" element={<ConnectionsPage />} />
      <Route path="/sql" element={<SqlProbe />} />
    </Routes>,
    "/connections",
  );
}

async function openForm(connectorTitle: RegExp) {
  await userEvent.click(await screen.findByRole("button", { name: /Add connection/ }));
  const dialog = await screen.findByRole("dialog", { name: "Add connection" });
  await userEvent.click(await within(dialog).findByRole("button", { name: connectorTitle }));
  return dialog;
}

describe("connections page", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("lists connections with plugin badge, masked URL and description", async () => {
    server({ connections: [shop, { ...shop, name: "feed", scheme: "kafka", url: "kafka://broker", description: null }] });
    renderPage();
    const row = (await screen.findByText("shop")).closest("tr") as HTMLElement;
    expect(within(row).getByText("postgres")).toBeInTheDocument();
    expect(await within(row).findByText("postgres plugin")).toBeInTheDocument();
    expect(within(row).getByText("postgres://bob:***@db:5432/shop")).toBeInTheDocument();
    expect(within(row).getByText("Orders DB")).toBeInTheDocument();
    expect(within(row).getByText("not tested")).toBeInTheDocument();
    // a scheme no installed plugin handles is called out
    const orphan = screen.getByText("feed").closest("tr") as HTMLElement;
    expect(await within(orphan).findByText("no plugin")).toBeInTheDocument();
  });

  it("adds a connection from the generated form and offers shortcuts", async () => {
    const { calls } = server({
      onCreate: (call, list) => {
        const body = call.body as { name: string };
        const connection = { ...shop, name: body.name, description: "Main DB" };
        list.push(connection);
        return json(created(connection, { warnings: ["port 5432 is the default"] }), 201);
      },
    });
    renderPage();
    const dialog = await openForm(/PostgreSQL/);

    // client-side validation: nothing is sent until the form is valid
    await userEvent.click(within(dialog).getByRole("button", { name: "Save and test" }));
    expect(within(dialog).getByText("Enter a name.")).toBeInTheDocument();
    expect(within(dialog).getByText("Host is required.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    await userEvent.type(within(dialog).getByLabelText(/^Connection name/), "Ware-house");
    expect(within(dialog).getByText(/lowercase letters, digits and underscores only/)).toBeInTheDocument();
    await userEvent.clear(within(dialog).getByLabelText(/^Connection name/));
    await userEvent.type(within(dialog).getByLabelText(/^Connection name/), "warehouse");
    await userEvent.type(within(dialog).getByLabelText("Description"), "Main DB");
    await userEvent.type(within(dialog).getByLabelText(/^Host/), "db");
    await userEvent.type(within(dialog).getByLabelText(/^Database/), "shop");
    await userEvent.type(within(dialog).getByLabelText("Password"), SECRET);
    await userEvent.click(within(dialog).getByRole("button", { name: "Save and test" }));

    expect(await within(dialog).findByText("Connection works")).toBeInTheDocument();
    const post = calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({
      name: "warehouse",
      description: "Main DB",
      replace: false,
      test: true,
      connector: "postgres",
      values: { host: "db", port: "5432", database: "shop", password: SECRET },
    });
    expect(within(dialog).getByText("port 5432 is the default")).toBeInTheDocument();
    expect(within(dialog).getByText("connected")).toBeInTheDocument();
    expect(within(dialog).getByText("16.2")).toBeInTheDocument();
    // the secret was sent once and is nowhere on screen any more
    expect(document.body.innerHTML).not.toContain(SECRET);
    // the list behind the dialog already shows the new connection and its check
    const row = (await screen.findAllByText("warehouse"))
      .map((el) => el.closest("tr"))
      .find((tr): tr is HTMLTableRowElement => tr !== null);
    expect(within(row as HTMLElement).getByText(/OK/)).toBeInTheDocument();

    await userEvent.click(within(dialog).getByRole("button", { name: /Query in SQL editor/ }));
    expect(await screen.findByText("sql editor: select * from warehouse.")).toBeInTheDocument();
  });

  it("offers to replace when the name is taken (409)", async () => {
    const { calls } = server({
      connections: [shop],
      onCreate: (call) => {
        const body = call.body as { name: string; replace: boolean };
        if (!body.replace) return apiError(409, "connection 'shop' already exists", "conflict");
        return json(created({ ...shop, url: "file://./data" }, { replaced: true }), 201);
      },
    });
    renderPage();
    const dialog = await openForm(/Local files/);
    await userEvent.type(within(dialog).getByLabelText(/^Connection name/), "shop");
    await userEvent.type(within(dialog).getByLabelText(/^Path/), "data");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save and test" }));

    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent("A connection named shop already exists");
    await userEvent.click(within(alert).getByRole("button", { name: "Replace existing connection" }));

    expect(await within(dialog).findByText(/replaced/)).toBeInTheDocument();
    const posts = calls.filter((c) => c.method === "POST").map((c) => (c.body as { replace: boolean }).replace);
    expect(posts).toEqual([false, true]);
  });

  it("shows a failed check clearly and lets the user edit, keep or delete", async () => {
    const { calls, list } = server({
      onCreate: (call, current) => {
        const body = call.body as { name: string; replace: boolean };
        const connection = { ...shop, name: body.name };
        if (!current.some((c) => c.name === body.name)) current.push(connection);
        return json(
          created(connection, {
            replaced: body.replace,
            check: { name: body.name, ok: false, message: "connection refused (127.0.0.1:1)", latency_ms: 4150, details: {} },
          }),
          201,
        );
      },
    });
    renderPage();
    const dialog = await openForm(/PostgreSQL/);
    await userEvent.type(within(dialog).getByLabelText(/^Connection name/), "pg");
    await userEvent.type(within(dialog).getByLabelText(/^Host/), "127.0.0.1");
    await userEvent.type(within(dialog).getByLabelText(/^Database/), "shop");
    await userEvent.type(within(dialog).getByLabelText("Password"), SECRET);
    await userEvent.click(within(dialog).getByRole("button", { name: "Save and test" }));

    expect(await within(dialog).findByText("Connection check failed")).toBeInTheDocument();
    expect(within(dialog).getByText("connection refused (127.0.0.1:1)")).toBeInTheDocument();
    expect(within(dialog).getByText(/saved anyway/)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Keep as is" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: /Query in SQL editor/ })).not.toBeInTheDocument();

    // edit: same name (locked), secrets cleared, next save replaces
    await userEvent.click(within(dialog).getByRole("button", { name: "Edit and replace" }));
    expect(within(dialog).getByLabelText(/^Connection name/)).toHaveAttribute("readonly");
    expect(within(dialog).getByLabelText(/^Host/)).toHaveValue("127.0.0.1");
    expect(within(dialog).getByLabelText("Password")).toHaveValue("");
    expect(document.body.innerHTML).not.toContain(SECRET);
    await userEvent.click(within(dialog).getByRole("button", { name: "Replace connection" }));
    await within(dialog).findByText("Connection check failed");
    expect((calls.filter((c) => c.method === "POST")[1]?.body as { replace: boolean }).replace).toBe(true);

    // delete straight from the failed result
    await userEvent.click(within(dialog).getByRole("button", { name: /Delete/ }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add connection" })).not.toBeInTheDocument());
    expect(list).toEqual([]);
  });

  it("adds a connection from a raw URL (advanced) and reports server validation errors", async () => {
    const { calls } = server({ onCreate: () => apiError(400, "unsupported URL scheme 'kafka'") });
    renderPage();
    const dialog = await openForm(/Advanced: enter a raw URL/);
    expect(within(dialog).getByText(/\$\{ENV_VAR\}/)).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText(/^Connection name/), "feed");
    await userEvent.type(within(dialog).getByLabelText(/^URL/), "broker:9092");
    await userEvent.click(within(dialog).getByLabelText("Test the connection after saving"));
    await userEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(within(dialog).getByText(/starts with a scheme/)).toBeInTheDocument();

    await userEvent.clear(within(dialog).getByLabelText(/^URL/));
    await userEvent.type(within(dialog).getByLabelText(/^URL/), "kafka://broker:9092");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByText("unsupported URL scheme 'kafka'")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      name: "feed",
      description: null,
      replace: false,
      test: false,
      url: "kafka://broker:9092",
    });
  });

  it("explains how to install connectors when no plugin provides one", async () => {
    server({ connectors: [] });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Add connection/ }));
    expect(await screen.findByText("No connector plugins installed")).toBeInTheDocument();
    expect(screen.getByText("pip install 'platybus[standard]'")).toBeInTheDocument();
  });

  it("filters the connector cards by search", async () => {
    server({});
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Add connection/ }));
    const dialog = await screen.findByRole("dialog", { name: "Add connection" });
    await within(dialog).findByRole("button", { name: /PostgreSQL/ });
    await userEvent.type(within(dialog).getByLabelText("Search connectors"), "folder");
    expect(within(dialog).queryByRole("button", { name: /PostgreSQL/ })).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: /Local files/ })).toBeInTheDocument();
  });

  it("deletes a connection after confirmation and mentions the secrets in .env", async () => {
    const { calls } = server({ connections: [shop] });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Delete shop" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete connection" });
    expect(dialog).toHaveTextContent(/secrets stay in the project's \.env/);
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);

    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("No connections yet")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "DELETE")?.path).toBe("/api/connections/shop");
  });

  it("browses objects with a prefix filter", async () => {
    const { calls } = server({ connections: [shop] });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Browse/ }));
    const dialog = await screen.findByRole("dialog", { name: /Browse shop/ });
    expect(await within(dialog).findByText("audit.log")).toBeInTheDocument();
    expect(within(dialog).getByText("3 objects")).toBeInTheDocument();

    await userEvent.type(within(dialog).getByLabelText("Prefix"), "public.");
    await userEvent.click(within(dialog).getByRole("button", { name: /List/ }));
    await waitFor(() => expect(within(dialog).queryByText("audit.log")).not.toBeInTheDocument());
    expect(within(dialog).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "public.orders",
      "public.customers",
    ]);
    expect(calls.at(-1)?.path).toBe("/api/connections/shop/objects?prefix=public.");
  });

  it("tests a connection and shows the failure message", async () => {
    mockApi((call) => {
      if (call.path === "/api/connectors") return json([postgres]);
      if (call.path === "/api/connections") return json([shop]);
      if (call.path === "/api/connections/shop:test") {
        return json({ name: "shop", ok: false, message: "password authentication failed", latency_ms: 31, details: {} });
      }
      return undefined;
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Test/ }));
    expect(await screen.findByText(/Failed/)).toBeInTheDocument();
    expect(screen.getByText("password authentication failed")).toBeInTheDocument();
  });
});
