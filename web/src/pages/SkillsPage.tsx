import { lazy, Suspense, useState, type FormEvent } from "react";
import { Link } from "react-router";

import { isApiError } from "../api/client";
import { useInstallSkill, useRemoveSkill, useSkill, useSkills, useUpdateSkill } from "../api/hooks/skills";
import { useProjectId } from "../api/project";
import type { Skill } from "../api/skills";
import { ConfirmDialog, Dialog } from "../components/Dialog";
import { Field } from "../components/Field";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, MissingFeature, QueryState, Skeleton } from "../components/States";
import { skillTemplate, skillNameError } from "../assistant/skillTemplate";

const CodeEditor = lazy(() => import("../editor/CodeEditor"));

function EditorDialog({ name, onClose }: { name: string; onClose: () => void }) {
  const skill = useSkill(name);
  const update = useUpdateSkill();
  const [text, setText] = useState<string | null>(null);
  const value = text ?? skill.data?.content ?? "";
  const dirty = text !== null && text !== skill.data?.content;
  const save = () => {
    if (!dirty) return;
    update.mutate({ name, content: value }, { onSuccess: () => setText(null) });
  };
  return (
    <Dialog
      open
      size="lg"
      onClose={onClose}
      title={
        <>
          {skill.data?.title ?? name} <span className="chip chip-sm mono">skills/{name}/SKILL.md</span>
        </>
      }
      footer={
        <>
          {update.isSuccess && !dirty ? (
            <span className="test-ok" role="status">
              <Icon name="check" size={12} /> Saved
            </span>
          ) : null}
          <button type="button" className="btn" onClick={onClose}>
            Close
          </button>
          <button type="button" className="btn btn-primary" disabled={!dirty || update.isPending} onClick={save}>
            {update.isPending ? <span className="spinner spinner-xs" /> : <Icon name="save" size={12} />}
            Save
          </button>
        </>
      }
    >
      <div className="stack">
        <p className="muted small">
          Instructions for the assistant, in Markdown. Skills are text only: nothing in them is executed.
        </p>
        <QueryState query={skill} skeleton={<Skeleton height={320} />}>
          {() => (
            <div className="skill-editor">
              <Suspense fallback={<Skeleton height={320} />}>
                <CodeEditor path={`skills/${name}/SKILL.md`} value={value} onChange={setText} onSave={save} height={340} />
              </Suspense>
            </div>
          )}
        </QueryState>
        {update.error ? <ErrorState error={update.error} title="Not saved" compact /> : null}
      </div>
    </Dialog>
  );
}

function NewSkillDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (name: string) => void }) {
  const project = useProjectId();
  const create = useInstallSkill(project);
  const [name, setName] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const error = skillNameError(name);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (error) return;
    create.mutate({ name, content: skillTemplate(name) }, { onSuccess: () => onCreated(name) });
  };
  return (
    <Dialog
      open
      onClose={onClose}
      title="New skill"
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" form="new-skill" className="btn btn-primary" disabled={create.isPending}>
            {create.isPending ? <span className="spinner spinner-xs" /> : null}
            Create
          </button>
        </>
      }
    >
      <form id="new-skill" className="stack" onSubmit={submit} noValidate>
        <Field
          id="skill-name"
          label="Name"
          required
          help="Lowercase letters, digits and hyphens: the folder under skills/."
          error={submitted ? error : null}
        >
          <input
            id="skill-name"
            className="input mono"
            autoFocus
            autoComplete="off"
            spellCheck={false}
            aria-describedby="skill-name-help"
            value={name}
            placeholder="revenue-metrics"
            onChange={(e) => setName(e.target.value.trim().toLowerCase())}
          />
        </Field>
        <p className="muted small">It starts from a template you then edit.</p>
        {create.error ? <ErrorState error={create.error} title="Not created" compact /> : null}
      </form>
    </Dialog>
  );
}

function SkillRow({ skill, onEdit, onRemove }: { skill: Skill; onEdit: () => void; onRemove: () => void }) {
  const update = useUpdateSkill();
  const enabled = update.isPending ? (update.variables.enabled ?? skill.enabled) : skill.enabled;
  return (
    <li className="skill-row">
      <input
        type="checkbox"
        role="switch"
        className="switch"
        aria-label={`Enable ${skill.title || skill.name}`}
        checked={enabled}
        disabled={update.isPending}
        onChange={(e) => update.mutate({ name: skill.name, enabled: e.target.checked })}
      />
      <div className="skill-main">
        <div className="skill-head">
          <span className="strong">{skill.title || skill.name}</span>
          <span className="chip chip-sm mono">{skill.name}</span>
          {skill.version ? <span className="muted small">v{skill.version}</span> : null}
          <span className="chip chip-sm">{skill.source}</span>
        </div>
        {skill.description ? <p className="card-desc small">{skill.description}</p> : null}
        {skill.tags.length > 0 ? (
          <div className="skill-tags">
            {skill.tags.map((t) => (
              <span key={t} className="chip chip-sm">
                #{t}
              </span>
            ))}
          </div>
        ) : null}
        {update.error ? <ErrorState error={update.error} title="Not changed" compact /> : null}
      </div>
      <div className="row-actions">
        <button type="button" className="btn btn-sm" aria-label={`Edit ${skill.title || skill.name}`} onClick={onEdit}>
          <Icon name="edit" size={12} /> Edit
        </button>
        <button
          type="button"
          className="btn btn-sm btn-ghost btn-icon"
          aria-label={`Remove ${skill.title || skill.name}`}
          title="Remove"
          onClick={onRemove}
        >
          <Icon name="trash" size={12} />
        </button>
      </div>
    </li>
  );
}

/** `/p/:project/skills`: the project's skills — enable, edit, remove, create. */
export function SkillsPage() {
  const project = useProjectId();
  const skills = useSkills();
  const remove = useRemoveSkill();
  const [editing, setEditing] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [removing, setRemoving] = useState<Skill | null>(null);
  const marketplace = `/marketplace?project=${encodeURIComponent(project)}`;

  return (
    <div className="page page-narrow">
      <PageHeader
        title="Skills"
        subtitle={
          <>
            Instructions the assistant loads when a task needs them. Stored in <code>skills/&lt;name&gt;/SKILL.md</code>.
          </>
        }
        actions={
          <>
            <Link className="btn btn-sm" to={marketplace}>
              <Icon name="store" size={12} /> Marketplace
            </Link>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => setCreating(true)}>
              <Icon name="plus" size={12} /> New skill
            </button>
          </>
        }
      />
      {isApiError(skills.error) && skills.error.isMissingEndpoint ? (
        <MissingFeature feature="Skills" />
      ) : (
        <QueryState query={skills}>
          {(list) =>
            list.length === 0 ? (
              <EmptyState title="No skills yet">
                Install one from the <Link to={marketplace}>marketplace</Link> or write your own.
              </EmptyState>
            ) : (
              <ul className="panel skill-list" aria-label="Installed skills">
                {list.map((s) => (
                  <SkillRow key={s.name} skill={s} onEdit={() => setEditing(s.name)} onRemove={() => setRemoving(s)} />
                ))}
              </ul>
            )
          }
        </QueryState>
      )}
      {editing ? <EditorDialog key={editing} name={editing} onClose={() => setEditing(null)} /> : null}
      {creating ? (
        <NewSkillDialog
          onClose={() => setCreating(false)}
          onCreated={(name) => {
            setCreating(false);
            setEditing(name);
          }}
        />
      ) : null}
      <ConfirmDialog
        open={removing !== null}
        title="Remove skill"
        confirmLabel="Remove"
        danger
        pending={remove.isPending}
        error={remove.error ? <ErrorState error={remove.error} title="Not removed" compact /> : null}
        onClose={() => {
          setRemoving(null);
          remove.reset();
        }}
        onConfirm={() => {
          if (removing) remove.mutate(removing.name, { onSuccess: () => setRemoving(null) });
        }}
      >
        <p>
          Remove “{removing?.title || removing?.name}” and delete <code>skills/{removing?.name}/</code> from the project?
        </p>
      </ConfirmDialog>
    </div>
  );
}
