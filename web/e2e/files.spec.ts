import { expect, test } from "@playwright/test";

import { createProject, deleteProject, setEditorText, uniqueId } from "./helpers";

test("edits and saves a file, guarding unsaved changes on navigation", async ({ page, request }) => {
  const id = uniqueId("files");
  await createProject(request, { id, template: "demo" });
  const text = `# Edited by the e2e test ${id}\n`;
  try {
    await page.goto(`/p/${id}/files`);
    await page.getByRole("button", { name: "README.md" }).click();
    await expect(page).toHaveURL(/path=README\.md/);
    await setEditorText(page, text);
    await expect(page.getByText("modified", { exact: true })).toBeVisible();

    // leaving the page inside the app asks first
    const nav = page.getByRole("navigation", { name: "Project" });
    await nav.getByRole("link", { name: "Runs" }).click();
    const dialog = page.getByRole("dialog", { name: "Leave with unsaved changes?" });
    await expect(dialog).toBeVisible();
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();
    await expect(page).toHaveURL(new RegExp(`/p/${id}/files`));

    // Ctrl/Cmd+S saves
    await page.locator(".monaco-editor .view-lines").click();
    await page.keyboard.press("ControlOrMeta+S");
    await expect(page.getByText("modified", { exact: true })).toBeHidden();
    await expect(page.getByText(/^saved /)).toBeVisible();
    const saved = await request.get(`/api/projects/${id}/files/content?path=README.md`);
    expect(((await saved.json()) as { content: string }).content).toBe(text);

    // nothing to lose: navigation is free
    await nav.getByRole("link", { name: "Runs" }).click();
    await expect(page).toHaveURL(new RegExp(`/p/${id}/runs$`));
    await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
  } finally {
    await deleteProject(request, id);
  }
});
