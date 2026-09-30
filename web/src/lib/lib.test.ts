import { afterEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, setToken, UNAUTHORIZED_EVENT } from "../api/client";
import { decodeFilter, effectiveValue, encodeFilter, filtersFromParams } from "../dashboards/filters";
import { completionEntries, qualifierBefore } from "../sql/completion";
import type { FilterSpec, TableDetail } from "../api/types";
import { formatCell, formatMs, isNumericType, quoteIdent } from "./format";

describe("format", () => {
  it("formats cells and durations", () => {
    expect(formatCell(null)).toBe("NULL");
    expect(formatCell(true)).toBe("true");
    expect(formatCell([1, 2])).toBe("[1,2]");
    expect(formatMs(12.4)).toBe("12 ms");
    expect(formatMs(1500)).toBe("1.50 s");
    expect(isNumericType("DECIMAL(12,2)")).toBe(true);
    expect(isNumericType("VARCHAR")).toBe(false);
    expect(quoteIdent('a"b')).toBe('"a""b"');
  });
});

describe("dashboard filters in the URL", () => {
  const period: FilterSpec = { name: "period", type: "daterange", default: "last_30_days" };
  const status: FilterSpec = { name: "status", type: "select" };
  const n: FilterSpec = { name: "n", type: "number", default: 5 };

  it("round-trips values", () => {
    expect(decodeFilter(period, "2024-01-01..2024-01-31")).toEqual({ from: "2024-01-01", to: "2024-01-31" });
    expect(encodeFilter({ from: "2024-01-01", to: "2024-01-31" })).toBe("2024-01-01..2024-01-31");
    expect(decodeFilter(period, "this_year")).toBe("this_year");
    expect(decodeFilter(status, "")).toBeNull();
    expect(decodeFilter(n, "7")).toBe(7);
    expect(encodeFilter(null)).toBe("");
  });

  it("only includes filters present in the URL, others use defaults", () => {
    const values = filtersFromParams([period, status, n], new URLSearchParams("status=&n=3"));
    expect(values).toEqual({ status: null, n: 3 });
    expect(effectiveValue(period, values)).toBe("last_30_days");
    expect(effectiveValue(status, values)).toBeNull();
    expect(effectiveValue({ name: "p", type: "daterange" }, {})).toBe("all_time");
  });
});

describe("sql completion", () => {
  const tables: TableDetail[] = [
    {
      schema: "marts",
      name: "orders",
      kind: "table",
      row_count: 3,
      comment: null,
      columns: [
        { name: "order_id", type: "BIGINT", nullable: false, position: 1, comment: null },
        { name: "amount", type: "DOUBLE", nullable: true, position: 2, comment: null },
      ],
    },
  ];

  it("parses the qualifier before the cursor", () => {
    expect(qualifierBefore("select * from marts.")).toEqual(["marts"]);
    expect(qualifierBefore("select marts.orders.am")).toEqual(["marts", "orders"]);
    expect(qualifierBefore("select am")).toBeNull();
  });

  it("offers tables after a schema and columns after a table", () => {
    expect(completionEntries(tables, "from marts.").map((e) => e.label)).toEqual(["orders"]);
    expect(completionEntries(tables, "select orders.").map((e) => e.label)).toEqual(["order_id", "amount"]);
    expect(completionEntries(tables, "select marts.orders.").map((e) => e.label)).toEqual(["order_id", "amount"]);
    const all = completionEntries(tables, "sel").map((e) => e.label);
    expect(all).toContain("marts.orders");
    expect(all).toContain("SELECT");
    expect(all).toContain("amount");
  });
});

describe("api client", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends the bearer token and parses JSON", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: 1 }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    setToken("secret");
    await expect(api("/api/x", { body: { a: 1 } })).resolves.toEqual({ ok: 1 });
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect((init.headers as Record<string, string>).authorization).toBe("Bearer secret");
    expect(init.method).toBe("POST");
  });

  it("maps the error envelope and signals 401", async () => {
    const onUnauthorized = vi.fn();
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ error: { code: "unauthorized", message: "missing token" } }), {
          status: 401,
        }),
      ),
    );
    const error = await api("/api/x").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 401, code: "unauthorized", message: "missing token" });
    expect(onUnauthorized).toHaveBeenCalledOnce();
    window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  });

  it("recognizes endpoints missing on this server", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "Not Found" }), { status: 404 })),
    );
    const error = (await api("/api/pipelines").catch((e: unknown) => e)) as ApiError;
    expect(error.isMissingEndpoint).toBe(true);
    const notFound = new ApiError(404, "not_found", "dashboard 'x' not found");
    expect(notFound.isMissingEndpoint).toBe(false);
  });
});
