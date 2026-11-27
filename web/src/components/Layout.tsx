import { useEffect, useState, type ReactNode } from "react";
import { NavLink, Outlet, useLocation, useParams } from "react-router";

import { getToken } from "../api/client";
import { useHub } from "../api/hooks/hub";
import { projectPath } from "../api/project";
import { Icon, type IconName } from "./Icon";
import { ProjectPicker } from "./ProjectPicker";
import { ThemeToggle } from "./ThemeToggle";
import { TokenDialog } from "./TokenDialog";

interface NavItem {
  to: string;
  label: string;
  icon: IconName;
  end?: boolean;
}

/** Project navigation, grouped by the three service planes. */
const PROJECT_NAV: { title: string | null; items: NavItem[] }[] = [
  { title: null, items: [{ to: "", label: "Overview", icon: "home", end: true }] },
  {
    title: "Ingestion",
    items: [
      { to: "/sources", label: "Sources", icon: "connections" },
      { to: "/ingestion", label: "Ingestion jobs", icon: "ingest" },
    ],
  },
  {
    title: "Transform",
    items: [
      { to: "/models", label: "Models", icon: "model" },
      { to: "/pipelines", label: "Pipelines", icon: "pipelines" },
      { to: "/runs", label: "Runs", icon: "history" },
    ],
  },
  {
    title: "Store",
    items: [
      { to: "/stores", label: "Stores", icon: "catalog" },
      { to: "/catalog", label: "Catalog", icon: "table" },
    ],
  },
  {
    title: "Analyze",
    items: [
      { to: "/sql", label: "SQL editor", icon: "sql" },
      { to: "/dashboards", label: "Dashboards", icon: "dashboard" },
    ],
  },
  {
    title: "Project",
    items: [
      { to: "/data", label: "Sample data", icon: "box" },
      { to: "/files", label: "Files", icon: "file" },
      { to: "/settings", label: "Settings", icon: "settings" },
    ],
  },
];

export function PageHeader({
  title,
  subtitle,
  actions,
  breadcrumb,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  breadcrumb?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div className="page-titles">
        {breadcrumb ? <div className="breadcrumb">{breadcrumb}</div> : null}
        <h1>{title}</h1>
        {subtitle ? <p className="page-subtitle">{subtitle}</p> : null}
      </div>
      {actions ? <div className="page-actions">{actions}</div> : null}
    </header>
  );
}

function HubLinks({ single, className }: { single: boolean; className: string }) {
  const links: NavItem[] = [
    ...(single ? [] : [{ to: "/", label: "Projects", icon: "projects" as const, end: true }]),
    { to: "/sandbox", label: "Sandbox", icon: "flask" },
    { to: "/services", label: "Services", icon: "grid" },
  ];
  return (
    <>
      {links.map((item) => (
        <NavLink
          key={item.to}
          to={item.to}
          end={item.end}
          className={className}
          // the text can be hidden on narrow screens: the name and tooltip stay
          aria-label={item.label}
          title={item.label}
        >
          <Icon name={item.icon} size={14} />
          <span>{item.label}</span>
        </NavLink>
      ))}
    </>
  );
}

/**
 * The console shell: a top bar with the project picker and hub-level links, and — inside
 * a project — a left navigation grouped by plane (ingestion, transform, store).
 */
export function Shell() {
  const hub = useHub();
  const { project } = useParams();
  const [menuOpen, setMenuOpen] = useState(false);
  const [tokenOpen, setTokenOpen] = useState(false);
  const location = useLocation();

  useEffect(() => setMenuOpen(false), [location.pathname]);

  const single = hub.data?.single === true;
  const needsToken = hub.data?.auth === true;
  const home = single && hub.data?.default_project ? projectPath(hub.data.default_project) : "/";

  return (
    <div className={`shell${menuOpen ? " menu-open" : ""}${project ? " in-project" : ""}`}>
      <header className="topbar">
        <button
          type="button"
          className="btn btn-ghost btn-icon menu-button"
          aria-label={menuOpen ? "Close menu" : "Open menu"}
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((v) => !v)}
        >
          <Icon name={menuOpen ? "close" : "menu"} size={16} />
        </button>
        <NavLink to={home} className="brand" aria-label="Platybus home">
          <img src="/mark.png" alt="" width={22} height={22} />
          <span className="brand-name">Platybus</span>
        </NavLink>
        {hub.data ? (
          single ? (
            project ? (
              <span className="chip" title="This server runs one project directly">
                <span className="mono">{project}</span>
              </span>
            ) : null
          ) : (
            <ProjectPicker current={project} />
          )
        ) : null}
        <div className="topbar-spacer" />
        <nav className="topbar-links" aria-label="Hub">
          <HubLinks single={single} className="topbar-link" />
        </nav>
        {hub.error ? (
          <span className="env" title="Cannot reach the Platybus server">
            <span className="dot dot-bad" />
            <span className="env-name">offline</span>
          </span>
        ) : null}
        {needsToken || getToken() ? (
          <button
            type="button"
            className="btn btn-ghost btn-icon"
            onClick={() => setTokenOpen(true)}
            aria-label="API token"
            title="API token"
          >
            <Icon name="key" />
          </button>
        ) : null}
        <ThemeToggle />
      </header>
      <div className="shell-body">
        <aside className="sidebar" aria-label="Main navigation">
          {project ? (
            <nav className="nav" aria-label="Project">
              {PROJECT_NAV.map((group) => (
                <div className="nav-group" key={group.title ?? "top"}>
                  {group.title ? <div className="nav-title">{group.title}</div> : null}
                  {group.items.map((item) => (
                    <NavLink key={item.to} to={projectPath(project, item.to)} end={item.end} className="nav-item">
                      <Icon name={item.icon} size={14} />
                      <span>{item.label}</span>
                    </NavLink>
                  ))}
                </div>
              ))}
            </nav>
          ) : null}
          <nav className="nav nav-hub" aria-label="Hub pages">
            <div className="nav-group">
              <div className="nav-title">Hub</div>
              <HubLinks single={single} className="nav-item" />
            </div>
          </nav>
          {hub.data ? (
            <div className="sidebar-foot">
              <div className="version" title={`Hub ${hub.data.name}`}>
                {hub.data.title} · v{hub.data.version}
              </div>
            </div>
          ) : null}
        </aside>
        <div className="scrim" onClick={() => setMenuOpen(false)} aria-hidden="true" />
        <main className="main">
          <Outlet />
        </main>
      </div>
      <TokenDialog open={tokenOpen} onClose={() => setTokenOpen(false)} />
    </div>
  );
}
