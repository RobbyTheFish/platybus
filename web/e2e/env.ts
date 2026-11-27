/** Where the end-to-end hub runs and how to reach the Python CLI. */
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

export const E2E_PORT = 8820;
export const BASE_URL = `http://127.0.0.1:${E2E_PORT}`;
/** The hub directory, set by the global setup (inherited by the test workers). */
export const HUB_ENV = "PLATYBUS_E2E_HUB";
export const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

/**
 * `uv run platybus <args>` in `cwd`, against this checkout. `--no-sync` keeps the
 * environment of `uv sync --all-packages --all-extras` (every plugin installed).
 */
export function platybus(args: string[], cwd: string): string {
  const result = spawnSync("uv", ["run", "--no-sync", "--project", REPO_ROOT, "platybus", ...args], {
    cwd,
    encoding: "utf-8",
    env: { ...process.env, NO_COLOR: "1", COLUMNS: "200" },
    timeout: 180_000,
  });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`;
  if (result.error) throw new Error(`platybus ${args.join(" ")}: ${result.error.message}`);
  if (result.status !== 0) throw new Error(`platybus ${args.join(" ")} exited with ${result.status}:\n${output}`);
  return output;
}
