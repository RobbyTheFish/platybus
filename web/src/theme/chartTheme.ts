import { useMemo } from "react";

import { useTheme, type ResolvedTheme } from "./context";

/** Chart colors resolved from the CSS tokens of the active theme. */
export interface ChartTheme {
  mode: ResolvedTheme;
  palette: string[];
  text: string;
  textSecondary: string;
  label: string;
  grid: string;
  axis: string;
  surface: string;
  border: string;
  good: string;
  critical: string;
  fontFamily: string;
  /** Legend / tooltip text size (px), from the density tokens. */
  fontSize: number;
  /** Axis and data label size (px). */
  fontSizeSmall: number;
}

const PALETTE_VARS = [1, 2, 3, 4, 5, 6, 7, 8].map((i) => `--chart-${i}`);

/** Read a CSS custom property from :root ("" when unavailable, e.g. in tests). */
export function cssVar(name: string): string {
  if (typeof document === "undefined") return "";
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

/** A pixel size from a density token (`fallback` when unavailable, e.g. in tests). */
export function cssPx(name: string, fallback: number): number {
  const value = Number.parseFloat(cssVar(name));
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

/** Default widget heights (px) follow the density tokens. */
export const widgetHeights = {
  chart: () => cssPx("--chart-height", 220),
  kpi: () => cssPx("--kpi-height", 44),
  table: () => cssPx("--table-height", 320),
};

export function readChartTheme(mode: ResolvedTheme): ChartTheme {
  return {
    mode,
    palette: PALETTE_VARS.map(cssVar).filter(Boolean),
    text: cssVar("--text"),
    textSecondary: cssVar("--text-2"),
    label: cssVar("--chart-label"),
    grid: cssVar("--chart-grid"),
    axis: cssVar("--chart-axis"),
    surface: cssVar("--surface"),
    border: cssVar("--border-strong"),
    good: cssVar("--good-text"),
    critical: cssVar("--critical-text"),
    fontFamily: cssVar("--font-sans") || "system-ui, sans-serif",
    fontSize: cssPx("--chart-font-size", 11),
    fontSizeSmall: cssPx("--chart-font-size-sm", 10),
  };
}

/** Chart theme that updates when the light/dark theme changes. */
export function useChartTheme(): ChartTheme {
  const { theme } = useTheme();
  return useMemo(() => readChartTheme(theme), [theme]);
}
