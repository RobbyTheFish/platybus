/**
 * Pure ECharts option builders. Widget results are already shaped by the server:
 * x/y charts get `[x, series1, series2, ...]`, pies get `[label, value]`.
 */
import type { AreaSpec, BarSpec, LineSpec, PieSpec, TabularResult } from "../api/types";
import type { ChartOption } from "../components/Chart";
import { formatCell, formatCompact, formatNumber, isDateType } from "../lib/format";
import type { ChartTheme } from "../theme/chartTheme";

type XYSpec = LineSpec | BarSpec | AreaSpec;

function toNumber(value: unknown): number | null {
  if (typeof value === "number") return value;
  if (typeof value === "string" && value.trim() !== "" && !Number.isNaN(Number(value))) {
    return Number(value);
  }
  return null;
}

function tooltipValue(value: unknown): string {
  if (typeof value === "number") return formatNumber(value);
  if (value === null || value === undefined) return "—";
  return String(value);
}

function baseText(theme: ChartTheme) {
  return { color: theme.textSecondary, fontFamily: theme.fontFamily, fontSize: theme.fontSizeSmall };
}

function tooltip(theme: ChartTheme) {
  return {
    backgroundColor: theme.surface,
    borderColor: theme.border,
    borderWidth: 1,
    textStyle: { color: theme.text, fontFamily: theme.fontFamily, fontSize: theme.fontSize },
    padding: [4, 8],
    extraCssText: "box-shadow: var(--shadow-pop); border-radius: 6px;",
  };
}

function legend(theme: ChartTheme, show: boolean) {
  return {
    show,
    type: "scroll" as const,
    top: 0,
    left: 0,
    icon: "roundRect",
    itemWidth: 8,
    itemHeight: 8,
    itemGap: 8,
    textStyle: { color: theme.textSecondary, fontFamily: theme.fontFamily, fontSize: theme.fontSize },
    pageTextStyle: { color: theme.textSecondary },
  };
}

export function buildXYOption(spec: XYSpec, result: TabularResult, theme: ChartTheme): ChartOption {
  const [xCol, ...seriesCols] = result.columns;
  const kind = spec.type;
  const horizontal = kind === "bar" && (spec as BarSpec).horizontal;
  const stack = kind !== "line" && (spec as BarSpec | AreaSpec).stack;
  const timeAxis = kind !== "bar" && xCol !== undefined && isDateType(xCol.type);
  const multi = seriesCols.length > 1;
  const smooth = kind !== "bar" && Boolean((spec as LineSpec | AreaSpec).smooth);

  const categories = result.rows.map((row) => formatCell(row[0] ?? null));
  const series = seriesCols.map((col, i) => {
    const index = i + 1;
    const data = result.rows.map((row) => {
      const y = toNumber(row[index]);
      return timeAxis ? [row[0], y] : y;
    });
    if (kind === "bar") {
      const radius = stack ? 0 : horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0];
      return {
        name: col.name,
        type: "bar" as const,
        data,
        stack: stack ? "total" : undefined,
        barMaxWidth: 28,
        barGap: "8%",
        itemStyle: {
          borderRadius: radius,
          borderColor: stack ? theme.surface : undefined,
          borderWidth: stack ? 1 : 0,
        },
        emphasis: { focus: "series" as const },
      };
    }
    return {
      name: col.name,
      type: "line" as const,
      data,
      smooth,
      stack: stack ? "total" : undefined,
      showSymbol: result.rows.length <= 1,
      symbol: "circle",
      symbolSize: 6,
      lineStyle: { width: 1.5 },
      areaStyle: kind === "area" ? { opacity: stack ? 0.55 : 0.18 } : undefined,
      emphasis: { focus: "series" as const, itemStyle: { borderColor: theme.surface, borderWidth: 2 } },
    };
  });

  const categoryAxis = {
    type: timeAxis ? ("time" as const) : ("category" as const),
    data: timeAxis ? undefined : categories,
    axisLine: { lineStyle: { color: theme.axis } },
    axisTick: { show: false },
    axisLabel: { ...baseText(theme), hideOverlap: true },
    splitLine: { show: false },
  };
  const valueAxis = {
    type: "value" as const,
    axisLine: { show: false },
    axisTick: { show: false },
    axisLabel: { ...baseText(theme), formatter: (v: number) => formatCompact(v) },
    splitLine: { lineStyle: { color: theme.grid, width: 1 } },
  };

  return {
    color: theme.palette,
    textStyle: { fontFamily: theme.fontFamily },
    aria: { enabled: true },
    animationDuration: 300,
    legend: legend(theme, multi),
    grid: { left: 4, right: 12, top: multi ? 26 : 8, bottom: 2, containLabel: true },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis" as const,
      axisPointer:
        kind === "bar"
          ? { type: "shadow" as const, shadowStyle: { color: theme.grid, opacity: 0.5 } }
          : { type: "line" as const, lineStyle: { color: theme.axis } },
      valueFormatter: tooltipValue,
    },
    xAxis: horizontal ? valueAxis : categoryAxis,
    yAxis: horizontal ? { ...categoryAxis, inverse: true } : valueAxis,
    series,
  };
}

export function buildPieOption(spec: PieSpec, result: TabularResult, theme: ChartTheme): ChartOption {
  const data = result.rows.map((row) => ({
    name: formatCell(row[0] ?? null),
    value: toNumber(row[1]) ?? 0,
  }));
  return {
    color: theme.palette,
    textStyle: { fontFamily: theme.fontFamily },
    aria: { enabled: true },
    animationDuration: 300,
    legend: { ...legend(theme, data.length > 1), orient: "horizontal" as const },
    tooltip: {
      ...tooltip(theme),
      trigger: "item" as const,
      valueFormatter: tooltipValue,
    },
    series: [
      {
        type: "pie" as const,
        name: result.columns[1]?.name ?? "value",
        radius: spec.donut === false ? ["0%", "68%"] : ["44%", "70%"],
        center: ["50%", "56%"],
        avoidLabelOverlap: true,
        itemStyle: { borderColor: theme.surface, borderWidth: 2, borderRadius: 4 },
        label: {
          color: theme.textSecondary,
          fontFamily: theme.fontFamily,
          fontSize: theme.fontSizeSmall,
          // names are in the legend; short labels never get truncated
          formatter: "{d}%",
        },
        labelLine: { lineStyle: { color: theme.axis } },
        data,
      },
    ],
  };
}
