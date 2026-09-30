import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type {
  AreaSpec,
  BarSpec,
  KpiSpec,
  LineSpec,
  MarkdownSpec,
  PieSpec,
  TableSpec,
  TabularResult,
} from "../../api/types";
import { renderWidget } from "./index";

// ECharts needs a real layout engine; capture the option instead of drawing.
vi.mock("../../components/Chart", () => ({
  Chart: ({ option, label }: { option: unknown; label?: string }) => (
    <div data-testid="chart" aria-label={label} data-option={JSON.stringify(option)} />
  ),
}));

interface SeriesOption {
  name: string;
  type: string;
  stack?: string;
  data: unknown[];
  areaStyle?: unknown;
}

function chartOption(): {
  series: SeriesOption[];
  xAxis: { type: string; data?: string[] };
  yAxis: { type: string };
  legend: { show: boolean };
  color: string[];
} {
  const raw = screen.getByTestId("chart").getAttribute("data-option");
  return JSON.parse(raw ?? "{}");
}

const base = { id: "w", title: "W", width: 6 } as const;

const daily: TabularResult = {
  columns: [
    { name: "day", type: "DATE" },
    { name: "placed", type: "DOUBLE" },
    { name: "shipped", type: "DOUBLE" },
  ],
  rows: [
    ["2024-01-01", 10, 5],
    ["2024-01-02", 12, null],
  ],
};

describe("kpi widget", () => {
  const spec: KpiSpec = { ...base, type: "kpi", width: 3, format: "number", currency: "USD" };

  it("formats the first value", () => {
    render(<>{renderWidget(spec, { columns: [{ name: "v", type: "BIGINT" }], rows: [[1234567]] })}</>);
    expect(screen.getByTestId("kpi-value")).toHaveTextContent(/1\.2M/);
  });

  it("formats currency with prefix/suffix and shows the change vs compare", () => {
    render(
      <>
        {renderWidget(
          { ...spec, format: "currency", suffix: "net", decimals: 2 },
          {
            columns: [
              { name: "v", type: "DOUBLE" },
              { name: "prev", type: "DOUBLE" },
            ],
            rows: [[110, 100]],
          },
        )}
      </>,
    );
    expect(screen.getByTestId("kpi-value")).toHaveTextContent("$110.00net");
    expect(screen.getByText(/\+10%/)).toBeInTheDocument();
  });

  it("renders percent and empty values", () => {
    const { rerender } = render(
      <>{renderWidget({ ...spec, format: "percent" }, { columns: [{ name: "r", type: "DOUBLE" }], rows: [[0.256]] })}</>,
    );
    expect(screen.getByTestId("kpi-value")).toHaveTextContent("25.6%");
    rerender(<>{renderWidget(spec, { columns: [{ name: "v", type: "BIGINT" }], rows: [[null]] })}</>);
    expect(screen.getByTestId("kpi-value")).toHaveTextContent("—");
  });
});

describe("chart widgets", () => {
  it("line: one series per column on a time axis, with legend", () => {
    const spec: LineSpec = { ...base, type: "line", smooth: false };
    render(<>{renderWidget(spec, daily)}</>);
    const option = chartOption();
    expect(option.xAxis.type).toBe("time");
    expect(option.series.map((s) => s.name)).toEqual(["placed", "shipped"]);
    expect(option.series[0]?.type).toBe("line");
    expect(option.series[1]?.data).toEqual([
      ["2024-01-01", 5],
      ["2024-01-02", null],
    ]);
    expect(option.legend.show).toBe(true);
  });

  it("bar: stacked and horizontal on a category axis", () => {
    const spec: BarSpec = { ...base, type: "bar", stack: true, horizontal: true };
    render(<>{renderWidget(spec, daily)}</>);
    const option = chartOption();
    expect(option.xAxis.type).toBe("value");
    expect(option.yAxis.type).toBe("category");
    expect(option.series.every((s) => s.type === "bar" && s.stack === "total")).toBe(true);
  });

  it("area: filled lines, single series has no legend", () => {
    const spec: AreaSpec = { ...base, type: "area", stack: false, smooth: true };
    const single: TabularResult = {
      columns: [
        { name: "status", type: "VARCHAR" },
        { name: "n", type: "BIGINT" },
      ],
      rows: [
        ["placed", 3],
        ["shipped", 4],
      ],
    };
    render(<>{renderWidget(spec, single)}</>);
    const option = chartOption();
    expect(option.xAxis).toMatchObject({ type: "category", data: ["placed", "shipped"] });
    expect(option.series[0]?.areaStyle).toBeTruthy();
    expect(option.legend.show).toBe(false);
  });

  it("pie: label/value pairs", () => {
    const spec: PieSpec = { ...base, type: "pie", donut: true };
    render(
      <>
        {renderWidget(spec, {
          columns: [
            { name: "status", type: "VARCHAR" },
            { name: "n", type: "BIGINT" },
          ],
          rows: [
            ["placed", 3],
            ["returned", 1],
          ],
        })}
      </>,
    );
    const option = chartOption() as unknown as { series: { data: { name: string; value: number }[] }[] };
    expect(option.series[0]?.data).toEqual([
      { name: "placed", value: 3 },
      { name: "returned", value: 1 },
    ]);
  });

  it("shows a no-data message for empty results", () => {
    render(<>{renderWidget({ ...base, type: "line" } as LineSpec, { ...daily, rows: [] })}</>);
    expect(screen.getByText(/No data/)).toBeInTheDocument();
    expect(screen.queryByTestId("chart")).toBeNull();
  });
});

describe("table widget", () => {
  it("paginates with the spec page size", async () => {
    const spec: TableSpec = { ...base, type: "table", width: 12, page_size: 2 };
    const rows = [["a"], ["b"], ["c"]];
    render(<>{renderWidget(spec, { columns: [{ name: "name", type: "VARCHAR" }], rows })}</>);
    const table = screen.getByRole("table", { name: "W" });
    expect(within(table).getAllByRole("row")).toHaveLength(3); // header + 2
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(within(table).getByText("c")).toBeInTheDocument();
  });
});

describe("markdown widget", () => {
  it("renders markdown and strips unsafe HTML", () => {
    const spec: MarkdownSpec = {
      ...base,
      type: "markdown",
      width: 12,
      content: "# Hello\n\n**bold** <img src=x onerror=alert(1)> <script>alert(2)</script>",
    };
    const { container } = render(<>{renderWidget(spec, undefined)}</>);
    expect(screen.getByRole("heading", { name: "Hello" })).toBeInTheDocument();
    expect(container.querySelector("strong")).toHaveTextContent("bold");
    expect(container.querySelector("script")).toBeNull();
    expect(container.innerHTML).not.toContain("onerror");
  });
});
