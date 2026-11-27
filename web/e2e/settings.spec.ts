import { expect, test } from "@playwright/test";

import { createProject, deleteProject, uniqueId } from "./helpers";

test("renames a project in Settings, then deletes it by typing its id", async ({ page, request }) => {
  const id = uniqueId("settings");
  await createProject(request, { id, title: "Before rename" });
  try {
    await page.goto(`/p/${id}/settings`);
    const name = page.getByLabel("Project name");
    await expect(name).toHaveValue("Before rename");
    await name.fill("After rename");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText("Saved", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: /Project: After rename/ })).toBeVisible();
    await page.reload();
    await expect(page.getByLabel("Project name")).toHaveValue("After rename");

    // delete from the project list: the button stays disabled until the id is typed
    await page.goto("/");
    const row = page.getByRole("row").filter({ hasText: id });
    await expect(row).toContainText("After rename");
    await row.getByRole("button", { name: `Delete project ${id}` }).click();
    const dialog = page.getByRole("dialog", { name: "Delete project" });
    const confirm = dialog.getByRole("button", { name: "Delete project" });
    await expect(confirm).toBeDisabled();
    await dialog.getByLabel("Project id to confirm").fill(id.slice(0, -1));
    await expect(confirm).toBeDisabled();
    await dialog.getByLabel("Project id to confirm").fill(id);
    await confirm.click();
    await expect(dialog).toBeHidden();
    await expect(page.getByRole("row").filter({ hasText: id })).toHaveCount(0);
    expect((await request.get(`/api/projects/${id}`)).status()).toBe(404);
  } finally {
    await deleteProject(request, id);
  }
});
