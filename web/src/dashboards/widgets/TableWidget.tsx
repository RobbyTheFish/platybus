import type { TableSpec, TabularResult } from "../../api/types";
import { ResultsGrid } from "../../components/ResultsGrid";

export function TableWidget({
  spec,
  result,
  height,
}: {
  spec: TableSpec;
  result: TabularResult;
  height?: number;
}) {
  return (
    <ResultsGrid
      columns={result.columns}
      rows={result.rows}
      pageSize={spec.page_size ?? 25}
      showTypes={false}
      maxHeight={height ?? 420}
      label={spec.title ?? "Table"}
    />
  );
}
