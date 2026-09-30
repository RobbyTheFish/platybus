import { useMemo } from "react";

import type { AreaSpec, BarSpec, LineSpec, PieSpec, TabularResult } from "../../api/types";
import { Chart } from "../../components/Chart";
import { useChartTheme } from "../../theme/chartTheme";
import { buildPieOption, buildXYOption } from "../chartOptions";

export const DEFAULT_CHART_HEIGHT = 280;

function NoData({ height }: { height: number }) {
  return (
    <div className="widget-nodata" style={{ height }}>
      No data for the selected filters
    </div>
  );
}

export function XYChartWidget({
  spec,
  result,
  height = DEFAULT_CHART_HEIGHT,
}: {
  spec: LineSpec | BarSpec | AreaSpec;
  result: TabularResult;
  height?: number;
}) {
  const theme = useChartTheme();
  const option = useMemo(() => buildXYOption(spec, result, theme), [spec, result, theme]);
  if (result.rows.length === 0) return <NoData height={height} />;
  return <Chart option={option} height={height} label={spec.title ?? `${spec.type} chart`} />;
}

export function PieWidget({
  spec,
  result,
  height = DEFAULT_CHART_HEIGHT,
}: {
  spec: PieSpec;
  result: TabularResult;
  height?: number;
}) {
  const theme = useChartTheme();
  const option = useMemo(() => buildPieOption(spec, result, theme), [spec, result, theme]);
  if (result.rows.length === 0) return <NoData height={height} />;
  return <Chart option={option} height={height} label={spec.title ?? "pie chart"} />;
}
