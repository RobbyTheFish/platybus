import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

import { expect, test } from "@playwright/test";

import { createProject, deleteProject, hubDir, uniqueId } from "./helpers";

test("creates an ingestion job from a file source with a local CSV and runs it", async ({ page, request }) => {
  const id = uniqueId("ingest");
  const folder = path.join(hubDir(), "inputs", id);
  mkdirSync(folder, { recursive: true });
  writeFileSync(path.join(folder, "people.csv"), "id,name,amount\n1,ann,10\n2,bob,20\n3,cid,30\n");
  await createProject(request, {
    id,
    sources: [{ name: "drop", connector: "file", values: { path: folder } }],
  });
  try {
    await page.goto(`/p/${id}/ingestion`);
    await page.getByRole("link", { name: /New ingestion job|New job/ }).first().click();
    await expect(page).toHaveURL(new RegExp(`/p/${id}/ingestion/new`));

    // the only source is picked and its files are listed
    await page.getByRole("checkbox", { name: "Select people.csv" }).check();
    const load = page.getByRole("group", { name: /Load people\.csv/ });
    await expect(load.getByLabel("Target table")).toHaveValue("raw.people");

    await page.getByLabel(/^Job name/).fill("load_people");
    await page.getByRole("button", { name: "Create job" }).click();
    await expect(page.getByText("pipelines/load_people.yml").first()).toBeVisible();

    await page.getByRole("button", { name: "Run now" }).click();
    await expect(page).toHaveURL(new RegExp(`/p/${id}/runs/`));
    await expect(page.locator(".badge-success").first()).toBeVisible({ timeout: 120_000 });
    await expect(page.locator(".badge-failed")).toHaveCount(0);

    // the table is in the catalog
    await page.goto(`/p/${id}/catalog/raw/people`);
    await expect(page.getByRole("heading", { name: /people/ })).toBeVisible();
    await expect(page.getByText("amount").first()).toBeVisible();
  } finally {
    await deleteProject(request, id);
  }
});
