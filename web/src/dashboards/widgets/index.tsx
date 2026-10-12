import type { ReactNode } from "react";

import type { TabularResult, WidgetSpec, WidgetType } from "../../api/types";
import { widgetHeights } from "../../theme/chartTheme";
import { PieWidget, XYChartWidget } from "./ChartWidgets";
import { KpiWidget } from "./KpiWidget";
import { MarkdownWidget } from "./MarkdownWidget";
import { TableWidget } from "./TableWidget";

/** Skeleton height while a widget loads (px). */
export function placeholderHeight(type: WidgetType, height?: number | null): number {
  if (height) return height;
  switch (type) {
    case "kpi":
      return widgetHeights.kpi();
    case "table":
      return widgetHeights.table();
    case "markdown":
      return 32;
    default:
      return widgetHeights.chart();
  }
}

/** Render a widget body from its spec and (shaped) query result. */
export function renderWidget(spec: WidgetSpec, result: TabularResult | undefined): ReactNode {
  const height = spec.height ?? undefined;
  switch (spec.type) {
    case "markdown":
      return <MarkdownWidget spec={spec} />;
    case "kpi":
      return result ? <KpiWidget spec={spec} result={result} /> : null;
    case "line":
    case "bar":
    case "area":
      return result ? <XYChartWidget spec={spec} result={result} height={height} /> : null;
    case "pie":
      return result ? <PieWidget spec={spec} result={result} height={height} /> : null;
    case "table":
      return result ? <TableWidget spec={spec} result={result} height={height} /> : null;
  }
}
