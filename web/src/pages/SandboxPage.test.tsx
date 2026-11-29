import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SANDBOX_POLL_MS } from "../api/hooks/sandbox";
import type { SandboxService, SandboxStatus } from "../api/types";
import { json, mockApi, renderApp } from "../test/utils";
import { SandboxPage } from "./SandboxPage";

function service(state: SandboxService["state"], healthy = state === "running"): SandboxService {
  return {
    name: "minio",
    title: "MinIO",
    kind: "storage",
    description: "S3-compatible object storage",
    image: "minio/minio:latest",
    plugin: "files",
    state,
    healthy,
    ports: [9000],
    endpoints: { s3: "http://127.0.0.1:9000" },
    depends_on: [],
    on_demand: false,
  };
}

function status(state: SandboxStatus["state"], svc: SandboxService): SandboxStatus {
  return { available: true, reason: null, state, error: null, services: [svc] };
}

describe("sandbox page", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("starts the sandbox and polls until it runs", async () => {
    let polls = 0;
    const calls = mockApi((call) => {
      if (call.path === "/api/sandbox" && call.method === "GET") {
        if (polls === 0) {
          polls += 1;
          return json(status("stopped", service("missing")));
        }
        polls += 1;
        return json(polls < 3 ? status("starting", service("starting")) : status("running", service("running")));
      }
      if (call.path === "/api/sandbox:start" && call.method === "POST") return json(status("starting", service("starting")), 202);
      if (call.path.startsWith("/api/sandbox/logs")) return json({ service: "minio", lines: ["ready on :9000"] });
      return undefined;
    });
    renderApp(<SandboxPage />, "/sandbox", null);
    expect(await screen.findByText("Stopped")).toBeInTheDocument();
    expect(screen.getByText(/fixed, publicly known credentials/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Start all/ }));
    expect(await screen.findByText(/first start downloads/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("Running")).toBeInTheDocument(), { timeout: SANDBOX_POLL_MS * 3 + 1000 });
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({});
    expect(calls.filter((c) => c.path === "/api/sandbox").length).toBeGreaterThanOrEqual(3);
    const table = screen.getByRole("table", { name: "Sandbox services" });
    const row = within(table).getByText("MinIO").closest("tr") as HTMLElement;
    expect(within(row).getByText("http://127.0.0.1:9000")).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("Service"), "minio");
    expect(await screen.findByText("ready on :9000")).toBeInTheDocument();
  }, 15_000);

  it("stops after confirmation, optionally deleting volumes", async () => {
    const calls = mockApi((call) => {
      if (call.path === "/api/sandbox") return json(status("running", service("running")));
      if (call.path === "/api/sandbox:stop") return json(status("stopped", service("exited")));
      return undefined;
    });
    renderApp(<SandboxPage />, "/sandbox", null);
    await userEvent.click(await screen.findByRole("button", { name: /Stop/ }));
    const dialog = await screen.findByRole("dialog", { name: "Stop the sandbox" });
    await userEvent.click(within(dialog).getByLabelText(/delete the sandbox data/));
    await userEvent.click(within(dialog).getByRole("button", { name: "Stop and delete data" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/api/sandbox:stop")?.body).toEqual({ volumes: true }));
  });

  it("starts and stops an on-demand service on its own", async () => {
    let up = false;
    const superset: () => SandboxService = () => ({
      ...service(up ? "running" : "missing"),
      name: "superset",
      title: "Apache Superset",
      kind: "bi",
      on_demand: true,
    });
    const calls = mockApi((call) => {
      if (call.path === "/api/sandbox" && call.method === "GET") return json(status("running", superset()));
      if (call.path === "/api/sandbox:start") {
        up = true;
        return json(status("running", superset()), 202);
      }
      if (call.path === "/api/sandbox:stop") {
        up = false;
        return json(status("running", superset()));
      }
      return undefined;
    });
    renderApp(<SandboxPage />, "/sandbox", null);
    const table = await screen.findByRole("table", { name: "Sandbox services" });
    expect(within(table).getByText("on demand")).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: /Start/ }));
    await waitFor(() => expect(calls.find((c) => c.path === "/api/sandbox:start")?.body).toEqual({ services: ["superset"] }));
    await userEvent.click(await within(table).findByRole("button", { name: "Stop Apache Superset" }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/api/sandbox:stop")?.body).toEqual({ volumes: false, services: ["superset"] }),
    );
  });

  it("says when the sandbox is not part of this build", async () => {
    mockApi(() => undefined);
    renderApp(<SandboxPage />, "/sandbox", null);
    expect(await screen.findByText("The sandbox is not available in this build")).toBeInTheDocument();
  });
});
