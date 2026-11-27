import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";

import { isApiError } from "../api/client";
import { useHub, useProjects } from "../api/hooks/hub";
import { useInstallSkill, useMarketplace } from "../api/hooks/skills";
import { projectPath } from "../api/project";
import type { MarketplaceSkill } from "../api/skills";
import { Dialog } from "../components/Dialog";
import { Field } from "../components/Field";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, MissingFeature, QueryState, Skeleton } from "../components/States";

/** Skills matching a search text (name, title, description, tags, author) and a tag. */
function filterSkills(skills: MarketplaceSkill[], query: string, tag: string | null): MarketplaceSkill[] {
  const q = query.trim().toLowerCase();
  return skills.filter((s) => {
    if (tag && !s.tags.includes(tag)) return false;
    if (!q) return true;
    return [s.name, s.title, s.description, s.author ?? "", ...s.tags].some((v) => v.toLowerCase().includes(q));
  });
}

function InstallDialog({
  skill,
  projects,
  initial,
  onClose,
  onInstalled,
}: {
  skill: MarketplaceSkill;
  projects: string[];
  initial: string | null;
  onClose: () => void;
  onInstalled: (project: string) => void;
}) {
  const install = useInstallSkill();
  const [target, setTarget] = useState(initial ?? projects[0] ?? "");
  return (
    <Dialog
      open
      onClose={onClose}
      title={`Install “${skill.title || skill.name}”`}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!target || install.isPending}
            onClick={() =>
              install.mutate({ project: target, name: skill.name }, { onSuccess: () => onInstalled(target) })
            }
          >
            {install.isPending ? <span className="spinner spinner-xs" /> : null}
            Install
          </button>
        </>
      }
    >
      <div className="stack">
        <p className="small">
          Copies the skill into <code>skills/{skill.name}/</code> of the project. You can edit or remove it there.
        </p>
        <Field id="install-project" label="Project">
          <select id="install-project" className="input" value={target} onChange={(e) => setTarget(e.target.value)}>
            {projects.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </Field>
        {install.error ? <ErrorState error={install.error} title="Not installed" compact /> : null}
      </div>
    </Dialog>
  );
}

function SkillCard({ skill, project, onInstall }: { skill: MarketplaceSkill; project: string | null; onInstall: () => void }) {
  return (
    <article className="card skill-card" aria-label={skill.title || skill.name}>
      <div className="card-title">
        <Icon name="book" />
        <span>{skill.title || skill.name}</span>
      </div>
      <div className="skill-head">
        <span className="chip chip-sm mono">{skill.name}</span>
        {skill.version ? <span className="muted small">v{skill.version}</span> : null}
        <span className="chip chip-sm" title={skill.plugin ? `From plugin ${skill.plugin}` : undefined}>
          {skill.source}
          {skill.plugin ? ` · ${skill.plugin}` : ""}
        </span>
      </div>
      <p className="card-desc small">{skill.description}</p>
      {skill.tags.length > 0 ? (
        <div className="skill-tags">
          {skill.tags.map((t) => (
            <span key={t} className="chip chip-sm">
              #{t}
            </span>
          ))}
        </div>
      ) : null}
      {skill.author ? <span className="muted small">by {skill.author}</span> : null}
      <div className="skill-card-foot">
        {skill.installed && project ? (
          <Link className="badge badge-success" to={projectPath(project, "/skills")}>
            <Icon name="check" size={11} /> Installed in {project}
          </Link>
        ) : null}
        <span className="toolbar-spacer" />
        <button type="button" className="btn btn-sm" onClick={onInstall} aria-label={`Install ${skill.title || skill.name} into project…`}>
          <Icon name="download" size={12} /> Install into project…
        </button>
      </div>
    </article>
  );
}

/** `/marketplace`: skills bundled with plugins and from the remote index; install into a project. */
export function MarketplacePage() {
  const hub = useHub();
  const projects = useProjects();
  const [params, setParams] = useSearchParams();
  const ids = useMemo(() => (projects.data ?? []).map((p) => p.id), [projects.data]);
  const fallback = hub.data?.default_project ?? ids[0] ?? null;
  const project = params.get("project") ?? fallback;
  const ready = params.get("project") !== null || hub.data !== undefined;
  const market = useMarketplace(ready ? project : null);
  const [query, setQuery] = useState("");
  const [tag, setTag] = useState<string | null>(null);
  const [installing, setInstalling] = useState<MarketplaceSkill | null>(null);
  const [installed, setInstalled] = useState<{ skill: string; project: string } | null>(null);

  const tags = useMemo(
    () => [...new Set((market.data ?? []).flatMap((s) => s.tags))].sort((a, b) => a.localeCompare(b)),
    [market.data],
  );
  const shown = useMemo(() => filterSkills(market.data ?? [], query, tag), [market.data, query, tag]);
  const targets = ids.length > 0 ? ids : project ? [project] : [];

  return (
    <div className="page">
      <PageHeader
        title="Marketplace"
        subtitle="Skills for the assistant: bundled with installed plugins, or from the project's marketplace URL."
        actions={
          targets.length > 0 ? (
            <label className="inline-field">
              <span className="small muted">Project</span>
              <select
                className="input input-sm"
                aria-label="Project"
                value={project ?? ""}
                onChange={(e) => setParams({ project: e.target.value }, { replace: true })}
              >
                {targets.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </label>
          ) : null
        }
      />
      {isApiError(market.error) && market.error.isMissingEndpoint ? (
        <MissingFeature feature="Skills" />
      ) : (
        <div className="stack">
          <div className="toolbar marketplace-filters">
            <input
              type="search"
              className="input input-search"
              aria-label="Search skills"
              placeholder="Search skills…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            {tags.length > 0 ? (
              <div className="skill-tags" role="group" aria-label="Filter by tag">
                <button
                  type="button"
                  className={`chip chip-link${tag === null ? " active" : ""}`}
                  aria-pressed={tag === null}
                  onClick={() => setTag(null)}
                >
                  All
                </button>
                {tags.map((t) => (
                  <button
                    key={t}
                    type="button"
                    className={`chip chip-link${tag === t ? " active" : ""}`}
                    aria-pressed={tag === t}
                    onClick={() => setTag(tag === t ? null : t)}
                  >
                    #{t}
                  </button>
                ))}
              </div>
            ) : null}
          </div>
          {installed ? (
            <div className="notice notice-ok" role="status">
              <div className="notice-title">
                <Icon name="check" /> Installed “{installed.skill}” into {installed.project}.{" "}
                <Link to={projectPath(installed.project, "/skills")}>Open its skills</Link>
              </div>
            </div>
          ) : null}
          <QueryState
            query={market}
            skeleton={
              <div className="card-grid">
                {[0, 1, 2].map((i) => (
                  <div className="card" key={i}>
                    <Skeleton height={16} width="50%" />
                    <Skeleton height={11} />
                  </div>
                ))}
              </div>
            }
          >
            {(all) =>
              all.length === 0 ? (
                <EmptyState title="The marketplace is empty">
                  Skills come from installed plugins and from a marketplace URL in a project&apos;s assistant settings.
                </EmptyState>
              ) : shown.length === 0 ? (
                <p className="muted small">No skill matches the filter.</p>
              ) : (
                <div className="card-grid">
                  {shown.map((s) => (
                    <SkillCard key={`${s.source}:${s.name}`} skill={s} project={project} onInstall={() => setInstalling(s)} />
                  ))}
                </div>
              )
            }
          </QueryState>
        </div>
      )}
      {installing ? (
        <InstallDialog
          skill={installing}
          projects={targets}
          initial={project}
          onClose={() => setInstalling(null)}
          onInstalled={(target) => {
            setInstalled({ skill: installing.title || installing.name, project: target });
            setInstalling(null);
          }}
        />
      ) : null}
    </div>
  );
}
