/** Shared helpers of the end-to-end specs. */
import { expect, type APIRequestContext, type Page } from "@playwright/test";

import { HUB_ENV } from "./env";

let counter = 0;

/** A project id no other test (or earlier run) uses: `<prefix>-<time>-<n>`. */
export function uniqueId(prefix: string): string {
  counter += 1;
  const stamp = Date.now().toString(36);
  const random = Math.floor(Math.random() * 36 ** 3).toString(36);
  return `${prefix}-${stamp}${random}-${counter}`;
}

export function hubDir(): string {
  const hub = process.env[HUB_ENV];
  if (!hub) throw new Error(`${HUB_ENV} is not set: run the specs with \`npm run e2e\``);
  return hub;
}

export interface NewProject {
  id: string;
  title?: string;
  template?: "empty" | "demo";
  dataset?: string;
  sources?: { name: string; connector: string; values: Record<string, string> }[];
}

/** Create a project through the API (DuckLake store, SQL engine): the setup of a test. */
export async function createProject(request: APIRequestContext, project: NewProject): Promise<void> {
  const response = await request.post("/api/projects", {
    data: {
      id: project.id,
      title: project.title ?? null,
      template: project.template ?? "empty",
      store: { name: "lake", type: "ducklake", settings: {} },
      transform: "sql",
      sources: project.sources ?? [],
      dataset: project.dataset ? { name: project.dataset } : null,
    },
    timeout: 120_000,
  });
  expect(response.status(), await response.text()).toBe(201);
}

/** Remove a test's project; it may already be gone (deleted by the test itself). */
export async function deleteProject(request: APIRequestContext, id: string): Promise<void> {
  const response = await request.delete(`/api/projects/${id}?purge=true`);
  expect([204, 404]).toContain(response.status());
}

/** Replace the text of the Monaco editor on the page (typed as one insertion: no autocomplete). */
export async function setEditorText(page: Page, text: string): Promise<void> {
  const editor = page.locator(".monaco-editor").first();
  await expect(editor).toBeVisible();
  await editor.locator(".view-lines").click();
  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.press("Delete");
  await page.keyboard.insertText(text);
}
