import { expect, test } from "@playwright/test";

import { createProject, deleteProject, uniqueId } from "./helpers";

test("runs the demo pipeline and shows the success in Runs", async ({ page, request }) => {
  const id = uniqueId("runs");
  await createProject(request, { id, template: "demo" });
  try {
    await page.goto(`/p/${id}/pipelines`);
    await page.getByRole("link", { name: "demo", exact: true }).click();
    await expect(page.getByRole("heading", { name: "demo" })).toBeVisible();
    await page.getByRole("button", { name: "Run now" }).click();

    // the run page follows the run until it ends
    await expect(page).toHaveURL(new RegExp(`/p/${id}/runs/`));
    await expect(page.locator(".badge-success").first()).toBeVisible({ timeout: 120_000 });
    await expect(page.locator(".badge-failed")).toHaveCount(0);

    // ...and the run history lists it
    await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Runs" }).click();
    await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
    const row = page.locator("table.data-grid tbody tr").first();
    await expect(row).toContainText("demo");
    await expect(row).toContainText("success");
  } finally {
    await deleteProject(request, id);
  }
});
