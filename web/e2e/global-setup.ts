/**
 * Start a real hub for the end-to-end tests: `platybus hub init <tmp>`, then
 * `platybus up -d --port 8820` inside it. The server serves the production build from
 * src/platybus/server/static/ (run `npm run build` first).
 */
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { createConnection } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";

import { BASE_URL, E2E_PORT, HUB_ENV, platybus, REPO_ROOT } from "./env";

function portInUse(port: number): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = createConnection({ host: "127.0.0.1", port });
    socket.once("connect", () => {
      socket.destroy();
      resolve(true);
    });
    socket.once("error", () => resolve(false));
  });
}

async function waitForHub(timeoutMs: number): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  let last = "";
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${BASE_URL}/api/hub`);
      if (response.ok) return;
      last = `HTTP ${response.status}`;
    } catch (error) {
      last = String(error);
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`the hub did not answer on ${BASE_URL} within ${timeoutMs} ms (${last})`);
}

export default async function globalSetup(): Promise<void> {
  const index = path.join(REPO_ROOT, "src", "platybus", "server", "static", "index.html");
  if (!existsSync(index)) {
    throw new Error(`No UI build at ${index}: run \`npm run build\` in web/ first.`);
  }
  if (await portInUse(E2E_PORT)) {
    throw new Error(`Port ${E2E_PORT} is already in use: stop whatever listens there (platybus down?).`);
  }
  const hub = mkdtempSync(path.join(tmpdir(), "platybus-e2e-"));
  try {
    platybus(["hub", "init", hub, "--name", "e2e"], REPO_ROOT);
    platybus(["up", "-d", "--port", String(E2E_PORT)], hub);
    process.env[HUB_ENV] = hub;
    await waitForHub(60_000);
    const html = await (await fetch(`${BASE_URL}/`)).text();
    if (!html.includes('id="root"')) throw new Error(`${BASE_URL}/ does not serve the UI build`);
  } catch (error) {
    try {
      platybus(["down"], hub);
    } catch {
      // not started
    }
    rmSync(hub, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
    throw error;
  }
}
