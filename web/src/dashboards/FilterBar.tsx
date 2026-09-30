import { useEffect, useState } from "react";

import { useFilterOptions, type FilterValues } from "../api/hooks/dashboards";
import type { FilterInput, FilterSpec, JsonScalar } from "../api/types";
import { DATERANGE_PRESETS, effectiveValue, encodeFilter, isDateRange } from "./filters";

interface ControlProps {
  dashboardId: string;
  spec: FilterSpec;
  value: FilterInput;
  onChange: (value: FilterInput) => void;
}

function DateRangeControl({ spec, value, onChange }: ControlProps) {
  const custom = isDateRange(value);
  const today = new Date().toISOString().slice(0, 10);
  const [from, setFrom] = useState(custom ? value.from : today);
  const [to, setTo] = useState(custom ? value.to : today);
  const selected = custom ? "custom" : typeof value === "string" ? value : "all_time";

  return (
    <div className="filter-daterange">
      <select
        id={`filter-${spec.name}`}
        className="input"
        value={selected}
        onChange={(e) => {
          if (e.target.value === "custom") onChange({ from, to });
          else onChange(e.target.value);
        }}
      >
        {DATERANGE_PRESETS.map((p) => (
          <option key={p.value} value={p.value}>
            {p.label}
          </option>
        ))}
        <option value="custom">Custom range…</option>
      </select>
      {custom ? (
        <>
          <input
            type="date"
            className="input"
            aria-label={`${spec.label ?? spec.name} from`}
            value={from}
            max={to}
            onChange={(e) => {
              setFrom(e.target.value);
              if (e.target.value) onChange({ from: e.target.value, to });
            }}
          />
          <span className="muted">–</span>
          <input
            type="date"
            className="input"
            aria-label={`${spec.label ?? spec.name} to`}
            value={to}
            min={from}
            onChange={(e) => {
              setTo(e.target.value);
              if (e.target.value) onChange({ from, to: e.target.value });
            }}
          />
        </>
      ) : null}
    </div>
  );
}

function SelectControl({ dashboardId, spec, value, onChange }: ControlProps) {
  const dynamic = Boolean(spec.options_sql);
  const remote = useFilterOptions(dashboardId, spec.name, dynamic);
  const options: JsonScalar[] = dynamic ? (remote.data?.options ?? []) : (spec.options ?? []);
  const current = value === null || value === undefined ? "" : String(value);
  return (
    <select
      id={`filter-${spec.name}`}
      className="input"
      value={current}
      onChange={(e) => {
        const picked = options.find((o) => String(o) === e.target.value);
        onChange(e.target.value === "" ? null : (picked ?? e.target.value));
      }}
    >
      <option value="">All</option>
      {current !== "" && !options.some((o) => String(o) === current) ? (
        <option value={current}>{current}</option>
      ) : null}
      {options.map((o) => (
        <option key={String(o)} value={String(o)}>
          {String(o)}
        </option>
      ))}
    </select>
  );
}

function InputControl({ spec, value, onChange }: ControlProps) {
  const [draft, setDraft] = useState(encodeFilter(value));
  useEffect(() => setDraft(encodeFilter(value)), [value]);
  const commit = () => {
    if (draft === encodeFilter(value)) return;
    if (draft === "") onChange(null);
    else if (spec.type === "number") {
      const n = Number(draft);
      if (!Number.isNaN(n)) onChange(n);
    } else onChange(draft);
  };
  return (
    <input
      id={`filter-${spec.name}`}
      className="input"
      type={spec.type === "number" ? "number" : "search"}
      value={draft}
      placeholder={spec.type === "number" ? "Any" : "Any"}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") commit();
      }}
    />
  );
}

export function FilterBar({
  dashboardId,
  filters,
  values,
  onChange,
  onReset,
}: {
  dashboardId: string;
  filters: FilterSpec[];
  values: FilterValues;
  onChange: (name: string, value: FilterInput) => void;
  onReset: () => void;
}) {
  if (filters.length === 0) return null;
  const dirty = Object.keys(values).length > 0;
  return (
    <div className="filter-bar" role="group" aria-label="Dashboard filters">
      {filters.map((spec) => {
        const props: ControlProps = {
          dashboardId,
          spec,
          value: effectiveValue(spec, values),
          onChange: (v) => onChange(spec.name, v),
        };
        return (
          <div className="filter" key={spec.name}>
            <label htmlFor={`filter-${spec.name}`}>{spec.label ?? spec.name}</label>
            {spec.type === "daterange" ? (
              <DateRangeControl {...props} />
            ) : spec.type === "select" ? (
              <SelectControl {...props} />
            ) : (
              <InputControl {...props} />
            )}
          </div>
        );
      })}
      {dirty ? (
        <button type="button" className="btn btn-ghost btn-sm filter-reset" onClick={onReset}>
          Reset
        </button>
      ) : null}
    </div>
  );
}
