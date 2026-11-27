import { describe, expect, it } from "vitest";

import { buildSpec, defaultTarget, kindOfObject, newLoad, parseSpec, presetOf, validateJob, type JobDraft } from "./spec";

function job(overrides: Partial<JobDraft> = {}): JobDraft {
  return { name: "load_shop", description: "", source: "shop", loads: [], schedule: "", ...overrides };
}

describe("ingestion job → pipeline spec", () => {
  it("builds one extract step per load in each of the four modes", () => {
    const full = newLoad("public.customers");
    const append = { ...newLoad("public.events"), mode: "append" as const };
    const incremental = { ...newLoad("public.orders"), mode: "incremental" as const, cursor: "updated_at", key: "id" };
    const merge = { ...newLoad("exports/items.parquet"), mode: "merge" as const, key: "shop_id, item_id", format: "parquet" as const };
    const spec = buildSpec(job({ loads: [full, append, incremental, merge], schedule: "0  6 * * *", description: "Nightly" }));
    expect(spec).toEqual({
      name: "load_shop",
      description: "Nightly",
      schedule: "0 6 * * *",
      extract: [
        { from: "shop", table: "public.customers", into: "raw.customers", mode: "full" },
        { from: "shop", table: "public.events", into: "raw.events", mode: "append" },
        { from: "shop", table: "public.orders", into: "raw.orders", mode: "incremental", cursor: "updated_at", key: "id" },
        {
          from: "shop",
          path: "exports/items.parquet",
          format: "parquet",
          into: "raw.items",
          mode: "merge",
          key: ["shop_id", "item_id"],
        },
      ],
    });
    expect(validateJob(job({ loads: [full, append, incremental, merge] }))).toEqual({});
  });

  it("validates cursor and key per mode", () => {
    const incremental = { ...newLoad("public.orders"), mode: "incremental" as const };
    const merge = { ...newLoad("public.items"), mode: "merge" as const };
    const full = { ...newLoad("public.users"), cursor: "updated_at" };
    const errors = validateJob(job({ loads: [incremental, merge, full] }));
    expect(errors[`load.${incremental.uid}.cursor`]).toMatch(/need a cursor/);
    expect(errors[`load.${merge.uid}.key`]).toMatch(/key column/);
    expect(errors[`load.${full.uid}.cursor`]).toMatch(/only used with incremental or merge/);
    expect(validateJob(job({ name: "Bad-Name", source: "" })).name).toBeDefined();
    expect(validateJob(job({ loads: [] })).loads).toBeDefined();
  });

  it("refuses two loads into one table and a malformed target", () => {
    const a = newLoad("public.orders");
    const b = { ...newLoad("archive.orders") };
    const c = { ...newLoad("x"), into: "orders" };
    const errors = validateJob(job({ loads: [a, b, c] }));
    expect(errors[`load.${b.uid}.into`]).toMatch(/Two loads/);
    expect(errors[`load.${c.uid}.into`]).toMatch(/schema\.table/);
  });

  it("reopens a saved spec and keeps what the editor does not show", () => {
    const original = {
      name: "load_shop",
      schedule: "0 * * * *",
      transform: { select: ["staging.*"] },
      checks: [{ model: "raw.orders", unique: ["id"] }],
      extract: [
        { from: "shop", query: "select * from orders", into: "raw.orders", mode: "merge", key: ["id"], retries: 5, options: { x: 1 } },
      ],
    };
    const draft = parseSpec(original);
    expect(draft.source).toBe("shop");
    expect(draft.schedule).toBe("0 * * * *");
    expect(draft.loads[0]).toMatchObject({ kind: "query", object: "select * from orders", mode: "merge", key: "id" });
    const rebuilt = buildSpec({ ...draft, schedule: "" }, original);
    expect(rebuilt.schedule).toBeUndefined();
    expect(rebuilt.transform).toEqual({ select: ["staging.*"] });
    expect(rebuilt.checks).toEqual(original.checks);
    expect(rebuilt.extract).toEqual([
      { from: "shop", query: "select * from orders", into: "raw.orders", mode: "merge", key: "id", retries: 5, options: { x: 1 } },
    ]);
  });

  it("guesses objects and targets", () => {
    expect(kindOfObject("public.orders")).toBe("table");
    expect(kindOfObject("orders.csv")).toBe("path");
    expect(kindOfObject("exports/2026/")).toBe("path");
    expect(defaultTarget("data/Order Items.csv.gz", "path")).toBe("raw.order_items");
    expect(defaultTarget("2026.events", "table")).toBe("raw.events");
    expect(presetOf("0 * * * *")?.label).toBe("Hourly");
    expect(presetOf("1 2 3 4 5")).toBeNull();
  });
});
