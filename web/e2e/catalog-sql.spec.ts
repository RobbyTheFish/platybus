import { expect, test } from "@playwright/test";

import { createProject, deleteProject, setEditorText, uniqueId } from "./helpers";

test("the catalog shows the loaded tables and the SQL editor returns rows", async ({ page, request }) => {
  const id = uniqueId("catalog");
  await createProject(request, { id, dataset: "jaffle_shop" });
  try {
    await page.goto(`/p/${id}/catalog`);
    const tree = page.locator(".split-side");
    for (const table of ["customers", "orders", "payments"]) {
      await expect(tree.getByRole("link", { name: table, exact: true })).toBeVisible();
    }
    await tree.getByRole("link", { name: "customers", exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`/p/${id}/catalog/jaffle_shop/customers`));
    await expect(page.getByRole("heading", { name: /customers/ })).toBeVisible();
    await expect(page.getByText("first_name").first()).toBeVisible();

    await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "SQL editor" }).click();
    await expect(page.getByRole("heading", { name: "SQL editor" })).toBeVisible();
    await setEditorText(page, "select id, first_name from jaffle_shop.customers order by id limit 5");
    await page.getByRole("button", { name: "Run query" }).click();

    const results = page.locator(".results");
    await expect(results.locator(".results-status")).toContainText("5 rows");
    await expect(results.getByRole("columnheader", { name: /first_name/ })).toBeVisible();
    await expect(results.getByRole("row")).toHaveCount(6); // header + 5 rows
  } finally {
    await deleteProject(request, id);
  }
});
