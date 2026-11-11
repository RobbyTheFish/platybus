import { useEffect, useId, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { useProjects } from "../api/hooks/hub";
import { projectPath } from "../api/project";
import type { ProjectSummary } from "../api/types";
import { errorMessage } from "../lib/errors";
import { Icon } from "./Icon";

function matches(project: ProjectSummary, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return [project.id, project.title, project.store?.type ?? "", ...Object.values(project.labels)].some((text) =>
    text.toLowerCase().includes(q),
  );
}

/**
 * Project switcher in the top bar: a searchable list of the hub's projects with their
 * primary store type, plus "New project" and "All projects".
 */
export function ProjectPicker({ current }: { current: string | undefined }) {
  const projects = useProjects();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const listId = useId();

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const close = () => {
    setOpen(false);
    setQuery("");
  };

  const list = projects.data ?? [];
  const active = list.find((p) => p.id === current);
  const visible = list.filter((p) => matches(p, query));

  return (
    <div className="picker" ref={root}>
      <button
        type="button"
        className="btn picker-button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-label={current ? `Project: ${active?.title ?? current}. Switch project` : "Select a project"}
        onClick={() => (open ? close() : setOpen(true))}
      >
        <Icon name="projects" size={13} />
        <span className="picker-label">{current ? (active?.title ?? current) : "Select a project"}</span>
        <Icon name="chevronDown" size={12} />
      </button>
      {open ? (
        <div className="picker-pop" role="dialog" aria-label="Switch project">
          <input
            className="input"
            type="search"
            aria-label="Search projects"
            placeholder="Search projects…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && visible[0]) {
                navigate(projectPath(visible[0].id));
                close();
              }
            }}
            autoFocus
          />
          <ul className="picker-list" id={listId} role="listbox" aria-label="Projects">
            {projects.error ? <li className="picker-empty test-fail">{errorMessage(projects.error)}</li> : null}
            {projects.isLoading ? <li className="picker-empty muted">Loading…</li> : null}
            {projects.data && list.length === 0 ? <li className="picker-empty muted">No projects yet.</li> : null}
            {list.length > 0 && visible.length === 0 ? (
              <li className="picker-empty muted">No project matches “{query}”.</li>
            ) : null}
            {visible.map((p) => (
              <li key={p.id} role="option" aria-selected={p.id === current}>
                <Link
                  to={projectPath(p.id)}
                  className={`picker-item${p.id === current ? " active" : ""}`}
                  onClick={close}
                >
                  <span className="picker-item-main">
                    <span className="picker-item-title">{p.title}</span>
                    <span className="mono muted small">{p.id}</span>
                  </span>
                  {p.status === "error" ? (
                    <span className="chip chip-sm chip-bad" title={p.error ?? undefined}>
                      error
                    </span>
                  ) : null}
                  {p.store ? <span className="chip chip-sm">{p.store.type}</span> : null}
                </Link>
              </li>
            ))}
          </ul>
          <div className="picker-foot">
            <Link className="btn btn-sm btn-primary" to="/new" onClick={close}>
              <Icon name="plus" size={12} /> New project
            </Link>
            <Link className="btn btn-sm" to="/" onClick={close}>
              All projects
            </Link>
          </div>
        </div>
      ) : null}
    </div>
  );
}
