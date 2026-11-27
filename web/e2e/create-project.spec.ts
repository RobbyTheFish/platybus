import { expect, test } from "@playwright/test";

import { deleteProject, uniqueId } from "./helpers";

test("creates a project: demo template, DuckLake, SQL engine and the jaffle_shop sample", async ({ page, request }) => {
  const id = uniqueId("wizard");
  const next = page.getByRole("button", { name: "Next", exact: true });
  try {
    await page.goto("/new");
    await expect(page.getByRole("heading", { name: "Create project" })).toBeVisible();

    // basics
    await page.getByLabel("Project name").fill("E2E wizard");
    await page.getByLabel(/^Project id/).fill(id);
    await page.getByRole("radio", { name: /Demo pipeline/ }).click();

    // a reload keeps the draft
    await page.reload();
    await expect(page.getByText("Your draft was restored")).toBeVisible();
    await expect(page.getByLabel(/^Project id/)).toHaveValue(id);
    await expect(page.getByRole("radio", { name: /Demo pipeline/ })).toHaveAttribute("aria-checked", "true");
    await next.click();

    // store: DuckLake needs no configuration and is preselected
    await expect(page.getByRole("button", { name: /Store/ }).and(page.locator('[aria-current="step"]'))).toBeVisible();
    const ducklake = page.getByRole("radio", { name: /DuckLake/ });
    await ducklake.click();
    await expect(ducklake).toHaveAttribute("aria-checked", "true");
    await next.click();

    // transform
    const sql = page.getByRole("radio", { name: /SQL models/ });
    await sql.click();
    await expect(sql).toHaveAttribute("aria-checked", "true");
    await next.click();

    // ingestion: the sample dataset, default options
    await page.getByLabel("Load a sample dataset into the primary store").selectOption("jaffle_shop");
    await expect(page.getByText(/Tables: customers, orders, payments/)).toBeVisible();
    await next.click();

    // review → create
    const review = page.locator("dl.review");
    await expect(review).toContainText(id);
    await expect(review).toContainText("Template: Demo pipeline");
    await expect(review).toContainText("DuckLake");
    await expect(review).toContainText("SQL models");
    await expect(review).toContainText("Sample data: Jaffle shop");
    await page.getByRole("button", { name: "Create project" }).click();

    // result screen
    await expect(page.getByRole("heading", { name: "Project created" })).toBeVisible({ timeout: 120_000 });
    await expect(page.getByText(`Project ${id} created`)).toBeVisible();
    await expect(page.getByText("lake is attached")).toBeVisible();
    await expect(page.getByText(/Loaded jaffle_shop into lake\.jaffle_shop/)).toBeVisible();
    await expect(page.getByText(/customers: 100 rows/)).toBeVisible();

    // the draft is gone: a new wizard starts empty
    await page.getByRole("link", { name: /Open the project/ }).click();
    await expect(page).toHaveURL(new RegExp(`/p/${id}$`));
    await page.goto("/new");
    await expect(page.getByLabel(/^Project id/)).toHaveValue("");
    await expect(page.getByText("Your draft was restored")).toHaveCount(0);
  } finally {
    await deleteProject(request, id);
  }
});
