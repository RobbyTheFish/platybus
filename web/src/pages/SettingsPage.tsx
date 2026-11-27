import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { useHub, useProject, useUpdateProject } from "../api/hooks/hub";
import { useProjectId, useProjectPath } from "../api/project";
import type { ProjectDetail } from "../api/types";
import { Field } from "../components/Field";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { ErrorState, QueryState } from "../components/States";
import { labelErrors, labelsOf, type LabelRow } from "../wizard/model";
import { DeleteProjectDialog } from "./HomePage";

function GeneralForm({ project }: { project: ProjectDetail }) {
  const update = useUpdateProject(project.id);
  const [title, setTitle] = useState(project.title);
  const [description, setDescription] = useState(project.description ?? "");
  const [labels, setLabels] = useState<LabelRow[]>(() =>
    Object.entries(project.labels).map(([key, value]) => ({ key, value })),
  );
  const [saved, setSaved] = useState(false);
  const errors = labelErrors(labels);
  const titleError = title.length > 120 ? "At most 120 characters." : null;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSaved(false);
    if (titleError || Object.keys(errors).length > 0) return;
    update.mutate(
      { title: title.trim() || project.id, description: description.trim() || null, labels: labelsOf(labels) },
      { onSuccess: () => setSaved(true) },
    );
  };

  const edit = () => {
    setSaved(false);
    update.reset();
  };

  return (
    <form className="panel stack" onSubmit={submit} noValidate aria-label="General">
      <h2 className="section-title">General</h2>
      <div className="form-grid">
        <Field id="set-title" label="Project name" error={titleError}>
          <input
            id="set-title"
            className="input"
            value={title}
            onChange={(e) => {
              edit();
              setTitle(e.target.value);
            }}
          />
        </Field>
        <Field id="set-id" label="Project id" help="Permanent: the directory name and part of every address.">
          <input id="set-id" className="input mono" value={project.id} readOnly aria-describedby="set-id-help" />
        </Field>
        <div className="form-wide">
          <Field id="set-description" label="Description">
            <textarea
              id="set-description"
              className="input textarea"
              rows={2}
              value={description}
              onChange={(e) => {
                edit();
                setDescription(e.target.value);
              }}
            />
          </Field>
        </div>
      </div>
      <fieldset className="check-list">
        <legend className="field-label">Labels</legend>
        {labels.map((row, i) => (
          <div className="list-row" key={i}>
            <input
              className="input input-sm mono"
              aria-label={`Label ${i + 1} key`}
              value={row.key}
              placeholder="key"
              onChange={(e) => {
                edit();
                setLabels((l) => l.map((r, j) => (j === i ? { ...r, key: e.target.value } : r)));
              }}
            />
            <input
              className="input input-sm mono"
              aria-label={`Label ${i + 1} value`}
              value={row.value}
              placeholder="value"
              onChange={(e) => {
                edit();
                setLabels((l) => l.map((r, j) => (j === i ? { ...r, value: e.target.value } : r)));
              }}
            />
            <button
              type="button"
              className="btn btn-sm btn-ghost btn-icon"
              aria-label={`Remove label ${i + 1}`}
              onClick={() => {
                edit();
                setLabels((l) => l.filter((_, j) => j !== i));
              }}
            >
              <Icon name="close" size={12} />
            </button>
            {errors[i] ? <span className="field-error">{errors[i]}</span> : null}
          </div>
        ))}
        <div>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              edit();
              setLabels((l) => [...l, { key: "", value: "" }]);
            }}
          >
            <Icon name="plus" size={12} /> Add label
          </button>
        </div>
      </fieldset>
      {update.error ? <ErrorState error={update.error} title="Not saved" compact /> : null}
      <div className="form-actions">
        <button type="submit" className="btn btn-primary" disabled={update.isPending}>
          {update.isPending ? <span className="spinner spinner-xs" /> : null}
          Save
        </button>
        {saved ? (
          <span className="test-ok" role="status">
            <Icon name="check" size={12} /> Saved
          </span>
        ) : null}
      </div>
    </form>
  );
}

/** Project settings: name, description, labels; plugins; deleting the project. */
export function SettingsPage() {
  const id = useProjectId();
  const project = useProject(id);
  const hub = useHub();
  const path = useProjectPath();
  const navigate = useNavigate();
  const [deleting, setDeleting] = useState(false);
  const single = hub.data?.single === true;
  return (
    <div className="page page-narrow">
      <PageHeader title="Settings" subtitle={<span className="mono">{project.data?.path ?? id}</span>} />
      <QueryState query={project}>
        {(p) => (
          <div className="stack-lg">
            <GeneralForm key={p.id} project={p} />
            <section className="panel stack">
              <h2 className="section-title">Plugins</h2>
              <p className="small">
                The transform engine and dashboard providers of this project, and plugin settings (
                <code>plugins.yml</code>).
              </p>
              <div>
                <Link className="btn btn-sm" to={path("/settings/plugins")}>
                  <Icon name="plugin" size={12} /> Open plugins
                </Link>
              </div>
            </section>
            <section className="panel stack">
              <h2 className="section-title">Assistant</h2>
              <p className="small">
                The LLM provider and model of the project&apos;s assistant, its limits, and the MCP server for external
                clients.
              </p>
              <div className="page-actions">
                <Link className="btn btn-sm" to={path("/settings/assistant")}>
                  <Icon name="sparkle" size={12} /> Assistant settings
                </Link>
                <Link className="btn btn-sm" to={path("/skills")}>
                  <Icon name="book" size={12} /> Skills
                </Link>
              </div>
            </section>
            {single ? null : (
              <section className="panel stack danger-zone" aria-label="Danger zone">
                <h2 className="section-title">Danger zone</h2>
                <p className="small">
                  Delete the project directory with its pipelines, models, files and local data. External stores keep
                  their data.
                </p>
                <div>
                  <button type="button" className="btn btn-danger btn-sm" disabled={p.external} onClick={() => setDeleting(true)}>
                    <Icon name="trash" size={12} /> Delete project
                  </button>
                  {p.external ? <span className="muted small"> Registered from outside the hub.</span> : null}
                </div>
              </section>
            )}
            <DeleteProjectDialog
              project={deleting ? p : null}
              onClose={() => setDeleting(false)}
              onDeleted={() => navigate("/", { replace: true })}
            />
          </div>
        )}
      </QueryState>
    </div>
  );
}
