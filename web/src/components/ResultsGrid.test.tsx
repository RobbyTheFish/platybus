import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ResultsGrid } from "./ResultsGrid";

const columns = [
  { name: "id", type: "INTEGER" },
  { name: "name", type: "VARCHAR" },
];

describe("ResultsGrid", () => {
  it("renders headers with types, numbers right-aligned and NULLs", () => {
    render(
      <ResultsGrid
        columns={columns}
        rows={[
          [2, "bob"],
          [1, null],
        ]}
      />,
    );
    const table = screen.getByRole("table", { name: "Query results" });
    expect(within(table).getByText("INTEGER")).toBeInTheDocument();
    expect(within(table).getByText("VARCHAR")).toBeInTheDocument();
    const nullCell = within(table).getByText("NULL");
    expect(nullCell).toHaveClass("null");
    expect(within(table).getByText("2")).toHaveClass("num");
  });

  it("sorts by a column on header click (asc, desc, off)", async () => {
    render(
      <ResultsGrid
        columns={columns}
        rows={[
          [2, "b"],
          [10, "c"],
          [1, "a"],
        ]}
      />,
    );
    const firstColumn = () =>
      screen
        .getAllByRole("row")
        .slice(1)
        .map((r) => within(r).getAllByRole("cell")[0]?.textContent);
    await userEvent.click(screen.getByRole("button", { name: "id" }));
    expect(firstColumn()).toEqual(["1", "2", "10"]);
    await userEvent.click(screen.getByRole("button", { name: /id/ }));
    expect(firstColumn()).toEqual(["10", "2", "1"]);
    await userEvent.click(screen.getByRole("button", { name: /id/ }));
    expect(firstColumn()).toEqual(["2", "10", "1"]);
  });

  it("paginates", async () => {
    const rows = Array.from({ length: 5 }, (_, i) => [i, `n${i}`]);
    render(<ResultsGrid columns={columns} rows={rows} pageSize={2} />);
    expect(screen.getByText("1 / 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous page" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(screen.getByText("n2")).toBeInTheDocument();
  });

  it("explains statements without a result set", () => {
    render(<ResultsGrid columns={[]} rows={[]} />);
    expect(screen.getByText(/no result set/)).toBeInTheDocument();
  });

  it("shows an empty-row placeholder", () => {
    render(<ResultsGrid columns={columns} rows={[]} />);
    expect(screen.getByText("No rows")).toBeInTheDocument();
  });
});
