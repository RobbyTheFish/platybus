import { lazy, Suspense, useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { useBlocker, useSearchParams, type BlockerFunction } from "react-router";

import { isApiError } from "../api/client";
import { useDeleteFile, useFileContent, useFileTree, useSaveFile } from "../api/hooks/files";
import type { FileEntry } from "../api/types";
import { ConfirmDialog, Dialog } from "../components/Dialog";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, QueryState, Skeleton } from "../components/States";
import { errorMessage } from "../lib/errors";
import { formatDateTime } from "../lib/format";

import { starterContent } from "../editor/files";

const CodeEditor = lazy(() => import("../editor/CodeEditor"));

interface TreeNode {
  entry: FileEntry;
  name: string;
  children: TreeNode[];
}

function buildTree(entries: FileEntry[]): TreeNode[] {
  const root: TreeNode[] = [];
  const dirs = new Map<string, TreeNode>();
  const sorted = [...entries].sort((a, b) => a.path.localeCompare(b.path));
  for (const entry of sorted) {
    const parts = entry.path.split("/");
    const node: TreeNode = { entry, name: parts[parts.length - 1] ?? entry.path, children: [] };
    const parent = dirs.get(parts.slice(0, -1).join("/"));
    (parent ? parent.children : root).push(node);
    if (entry.kind === "dir") dirs.set(entry.path, node);
  }
  const order = (nodes: TreeNode[]) => {
    nodes.sort((a, b) =>
      a.entry.kind === b.entry.kind ? a.name.localeCompare(b.name) : a.entry.kind === "dir" ? -1 : 1,
    );
    for (const n of nodes) order(n.children);
  };
  order(root);
  return root;
}

function Tree({
  nodes,
  current,
  onOpen,
  depth = 0,
}: {
  nodes: TreeNode[];
  current: string | null;
  onOpen: (path: string) => void;
  depth?: number;
}) {
  return (
    <ul className={depth === 0 ? "tree" : "tree-children"}>
      {nodes.map((node) => (
        <TreeItem key={node.entry.path} node={node} current={current} onOpen={onOpen} depth={depth} />
      ))}
    </ul>
  );
}

function TreeItem({
  node,
  current,
  onOpen,
  depth,
}: {
  node: TreeNode;
  current: string | null;
  onOpen: (path: string) => void;
  depth: number;
}) {
  const containsCurrent = current?.startsWith(`${node.entry.path}/`) ?? false;
  const [open, setOpen] = useState(depth === 0 || containsCurrent);
  useEffect(() => {
    if (containsCurrent) setOpen(true);
  }, [containsCurrent]);
  if (node.entry.kind === "dir") {
    return (
      <li>
        <button type="button" className="tree-row" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          <Icon name={open ? "chevronDown" : "chevronRight"} size={14} />
          <Icon name="folder" size={14} className="muted" />
          <span className="tree-label">{node.name}</span>
        </button>
        {open ? (
          node.children.length ? (
            <Tree nodes={node.children} current={current} onOpen={onOpen} depth={depth + 1} />
          ) : (
            <ul className="tree-children">
              <li className="tree-empty muted small">empty</li>
            </ul>
          )
        ) : null}
      </li>
    );
  }
  return (
    <li>
      <button
        type="button"
        className={`tree-row tree-leaf${current === node.entry.path ? " active" : ""}`}
        aria-current={current === node.entry.path ? "true" : undefined}
        onClick={() => onOpen(node.entry.path)}
      >
        <Icon name="file" size={14} className="muted" />
        <span className="tree-label">{node.name}</span>
      </button>
    </li>
  );
}

function NewFileDialog({
  open,
  initial,
  onClose,
  onCreated,
}: {
  open: boolean;
  initial: string;
  onClose: () => void;
  onCreated: (path: string) => void;
}) {
  const save = useSaveFile();
  const [path, setPath] = useState(initial);
  useEffect(() => {
    if (open) {
      setPath(initial);
      save.reset();
    }
    // reset only when the dialog opens
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initial]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const clean = path.trim().replace(/^\/+/, "");
    if (!clean || clean.endsWith("/")) return;
    save.mutate({ path: clean, content: starterContent(clean), create: true }, { onSuccess: () => onCreated(clean) });
  };
  return (
    <Dialog open={open} onClose={onClose} title="New file">
      <form className="stack" onSubmit={submit}>
        <label className="field">
          <span className="field-label">Path</span>
          <input
            className="input mono"
            aria-label="New file path"
            value={path}
            placeholder="models/staging/stg_orders.sql"
            onChange={(e) => setPath(e.target.value)}
            autoFocus
          />
          <span className="field-help">
            Inside a project folder (pipelines/, models/, dashboards/, seeds/…). YAML, SQL, CSV, Markdown, JSON or text.
          </span>
        </label>
        {save.error ? <ErrorState error={save.error} title="Could not create the file" compact /> : null}
        <div className="dialog-actions">
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={save.isPending || !path.trim() || path.trim().endsWith("/")}>
            Create
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function FileEditor({
  path,
  onDirtyChange,
  onDeleted,
}: {
  path: string;
  onDirtyChange: (dirty: boolean) => void;
  onDeleted: () => void;
}) {
  const content = useFileContent(path);
  const save = useSaveFile();
  const remove = useDeleteFile();
  const [draft, setDraft] = useState<string | null>(null);
  const [problems, setProblems] = useState<string[] | null>(null);
  const [deleting, setDeleting] = useState(false);

  const base = content.data?.content;
  const value = draft ?? base ?? "";
  const dirty = draft !== null && draft !== base;

  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);

  const doSave = useCallback(() => {
    if (draft === null || save.isPending) return;
    save.mutate(
      { path, content: draft, create: false },
      {
        onSuccess: (saved) => {
          setDraft(null);
          setProblems(saved.problems);
        },
        // a rejected save (400 on config files) keeps the buffer as typed
      },
    );
  }, [draft, path, save]);

  if (content.error) {
    return <ErrorState error={content.error} title={`Cannot open ${path}`} />;
  }
  if (content.data === undefined) return <Skeleton height={320} />;

  const shownProblems = problems ?? content.data.problems;
  const rejected = isApiError(save.error) && save.error.status === 400;
  return (
    <div className="file-editor">
      <div className="file-bar">
        <span className="mono strong">{path}</span>
        {dirty ? (
          <span className="chip chip-sm chip-warn" title="Unsaved changes">
            modified
          </span>
        ) : (
          <span className="muted small">saved {formatDateTime(content.data.modified_at)}</span>
        )}
        <span className="toolbar-spacer" />
        <button
          type="button"
          className="btn btn-sm"
          disabled={!dirty}
          onClick={() => {
            setDraft(null);
            save.reset();
          }}
        >
          Revert
        </button>
        <button type="button" className="btn btn-sm btn-primary" disabled={!dirty || save.isPending} onClick={doSave} title="Ctrl/Cmd+S">
          {save.isPending ? <span className="spinner spinner-xs" /> : <Icon name="save" size={12} />} Save
        </button>
        <button
          type="button"
          className="btn btn-sm btn-ghost btn-icon"
          aria-label={`Delete ${path}`}
          title="Delete file"
          onClick={() => {
            remove.reset();
            setDeleting(true);
          }}
        >
          <Icon name="trash" size={12} />
        </button>
      </div>
      {save.error ? (
        <div className="notice notice-error" role="alert">
          <div className="notice-title">
            <Icon name="alert" /> {rejected ? "Not saved: the file would break the project" : "Could not save"}
          </div>
          <pre className="notice-message">{errorMessage(save.error)}</pre>
          {rejected ? <p className="notice-text">Your changes are still in the editor: fix them and save again.</p> : null}
        </div>
      ) : null}
      {shownProblems.length > 0 && !dirty ? (
        <div className="notice notice-warn" role="status" aria-label="Problems">
          <div className="notice-title">
            <Icon name="alert" /> {shownProblems.length} problem{shownProblems.length === 1 ? "" : "s"} in this file
          </div>
          <ul className="problems">
            {shownProblems.map((p) => (
              <li key={p}>
                <pre className="notice-message">{p}</pre>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <div className="editor-panel panel file-editor-body">
        <Suspense fallback={<Skeleton height={320} />}>
          <CodeEditor path={path} value={value} onChange={(v) => setDraft(v)} onSave={doSave} />
        </Suspense>
      </div>
      <ConfirmDialog
        open={deleting}
        title="Delete file"
        confirmLabel="Delete"
        danger
        pending={remove.isPending}
        error={remove.error ? <ErrorState error={remove.error} title="Could not delete" compact /> : null}
        onClose={() => setDeleting(false)}
        onConfirm={() =>
          remove.mutate(path, {
            onSuccess: () => {
              setDeleting(false);
              onDeleted();
            },
          })
        }
      >
        <p>
          Delete <span className="mono strong">{path}</span>? This cannot be undone.
        </p>
      </ConfirmDialog>
    </div>
  );
}

/** `/files`: the project's code — pipelines, models, dashboards, config — in a Monaco editor. */
export default function FilesPage() {
  const tree = useFileTree();
  const [params, setParams] = useSearchParams();
  const current = params.get("path");
  const newPrefix = params.get("new");
  const [dirty, setDirty] = useState(false);
  const [pending, setPending] = useState<string | null>(null);
  const [creating, setCreating] = useState(newPrefix !== null);
  const nodes = useMemo(() => buildTree(tree.data ?? []), [tree.data]);

  // closing the tab with unsaved changes asks the browser to confirm
  useEffect(() => {
    if (!dirty) return;
    const onUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", onUnload);
    return () => window.removeEventListener("beforeunload", onUnload);
  }, [dirty]);

  // leaving the page inside the app (links, navigation, back/forward) asks too; switching
  // files stays on this page and has its own confirmation below
  const blocker = useBlocker(
    useCallback<BlockerFunction>(
      ({ currentLocation, nextLocation }) => dirty && currentLocation.pathname !== nextLocation.pathname,
      [dirty],
    ),
  );
  useEffect(() => {
    if (blocker.state === "blocked" && !dirty) blocker.reset();
  }, [blocker, dirty]);

  const open = (path: string | null) => {
    setDirty(false);
    setPending(null);
    setParams(path ? { path } : {});
  };
  const request = (path: string) => {
    if (path === current) return;
    if (dirty) setPending(path);
    else open(path);
  };

  return (
    <div className="page page-split">
      <aside className="split-side panel">
        <div className="split-side-head">
          <strong>Files</strong>
          <button type="button" className="btn btn-xs" onClick={() => setCreating(true)}>
            <Icon name="plus" size={11} /> New
          </button>
        </div>
        <QueryState query={tree} feature="Files">
          {(entries) =>
            entries.length === 0 ? (
              <p className="muted small tree-empty">No files.</p>
            ) : (
              <Tree nodes={nodes} current={current} onOpen={request} />
            )
          }
        </QueryState>
      </aside>
      <section className="split-main">
        {current ? (
          <FileEditor key={current} path={current} onDirtyChange={setDirty} onDeleted={() => open(null)} />
        ) : (
          <>
            <PageHeader
              title="Files"
              subtitle="The project as code: pipelines, models, dashboards, stores, sources and settings."
            />
            <EmptyState title="Open a file">
              Pick a file on the left. Saving re-reads the project: pipelines, models and stores change at once. Config
              files (platybus.yml, stores.yml, connections.yml) are only saved when they stay valid.
            </EmptyState>
          </>
        )}
      </section>
      <NewFileDialog
        open={creating}
        initial={newPrefix ?? (current ? current.replace(/[^/]+$/, "") : "models/")}
        onClose={() => {
          setCreating(false);
          if (newPrefix !== null) setParams(current ? { path: current } : {}, { replace: true });
        }}
        onCreated={(path) => {
          setCreating(false);
          open(path);
        }}
      />
      <ConfirmDialog
        open={pending !== null}
        title="Discard changes?"
        confirmLabel="Discard"
        danger
        onClose={() => setPending(null)}
        onConfirm={() => open(pending)}
      >
        <p>
          <span className="mono">{current}</span> has unsaved changes. Open <span className="mono">{pending}</span> and
          discard them?
        </p>
      </ConfirmDialog>
      <ConfirmDialog
        open={blocker.state === "blocked"}
        title="Leave with unsaved changes?"
        confirmLabel="Discard and leave"
        danger
        onClose={() => blocker.reset?.()}
        onConfirm={() => blocker.proceed?.()}
      >
        <p>
          <span className="mono">{current}</span> has unsaved changes. Leave the page and discard them?
        </p>
      </ConfirmDialog>
    </div>
  );
}
