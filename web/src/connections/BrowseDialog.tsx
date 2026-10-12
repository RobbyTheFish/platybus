import { useState, type FormEvent } from "react";

import { useConnectionObjects } from "../api/hooks/connections";
import { Dialog } from "../components/Dialog";
import { Icon } from "../components/Icon";
import { ErrorState, Skeleton } from "../components/States";

const SHOWN_LIMIT = 500;

/** Tables of a database connection or keys of an object store, filtered by prefix. */
export function BrowseDialog({ name, onClose }: { name: string | null; onClose: () => void }) {
  return (
    <Dialog
      open={name !== null}
      onClose={onClose}
      size="lg"
      title={
        <>
          Browse <span className="mono">{name}</span>
        </>
      }
    >
      {name !== null ? <Objects name={name} /> : null}
    </Dialog>
  );
}

function Objects({ name }: { name: string }) {
  const [input, setInput] = useState("");
  const [prefix, setPrefix] = useState("");
  const objects = useConnectionObjects(name, prefix);

  const apply = (e: FormEvent) => {
    e.preventDefault();
    if (input.trim() === prefix) void objects.refetch();
    else setPrefix(input.trim());
  };

  const list = objects.data?.objects ?? [];
  return (
    <div className="stack">
      <form className="input-group" onSubmit={apply}>
        <input
          className="input mono"
          type="search"
          aria-label="Prefix"
          placeholder="Prefix, e.g. public. or raw/2026/"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          autoFocus
        />
        <button type="submit" className="btn" disabled={objects.isFetching}>
          {objects.isFetching ? <span className="spinner spinner-xs" /> : <Icon name="search" />}
          List
        </button>
      </form>
      {objects.error ? (
        <ErrorState error={objects.error} title="Could not list objects" compact />
      ) : objects.data === undefined ? (
        <Skeleton height={120} />
      ) : list.length === 0 ? (
        <p className="muted">{prefix ? `Nothing starts with “${prefix}”.` : "This connection has no objects."}</p>
      ) : (
        <>
          <p className="muted small">
            {list.length} object{list.length === 1 ? "" : "s"}
            {prefix ? ` starting with “${prefix}”` : ""}
            {list.length > SHOWN_LIMIT ? ` · showing the first ${SHOWN_LIMIT}, narrow the prefix` : ""}
          </p>
          <ul className="object-list" aria-label="Objects">
            {list.slice(0, SHOWN_LIMIT).map((object) => (
              <li key={object} className="mono">
                {object}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
