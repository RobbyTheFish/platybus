import { useEffect, useState, type ReactNode } from "react";
import { NavLink, Outlet, useLocation } from "react-router";

import { getToken } from "../api/client";
import { useHealth } from "../api/hooks/catalog";
import { Icon, type IconName } from "./Icon";
import { ThemeToggle } from "./ThemeToggle";
import { TokenDialog } from "./TokenDialog";

const NAV: { to: string; label: string; icon: IconName }[] = [
  { to: "/dashboards", label: "Dashboards", icon: "dashboard" },
  { to: "/catalog", label: "Catalog", icon: "catalog" },
  { to: "/sql", label: "SQL editor", icon: "sql" },
  { to: "/pipelines", label: "Pipelines", icon: "pipelines" },
  { to: "/connections", label: "Connections", icon: "connections" },
  { to: "/plugins", label: "Plugins", icon: "plugin" },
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

function Brand() {
  return (
    <NavLink to="/" className="brand" aria-label="Platybus home">
      <img src="/mark.png" alt="" width={22} height={22} />
      <span className="brand-name">Platybus</span>
    </NavLink>
  );
}

export function Layout() {
  const health = useHealth();
  const [menuOpen, setMenuOpen] = useState(false);
  const [tokenOpen, setTokenOpen] = useState(false);
  const location = useLocation();

  useEffect(() => setMenuOpen(false), [location.pathname]);

  const needsToken = health.data?.auth === true;

  return (
    <div className={`app${menuOpen ? " menu-open" : ""}`}>
      <header className="topbar">
        <button
          type="button"
          className="btn btn-ghost btn-icon"
          aria-label={menuOpen ? "Close menu" : "Open menu"}
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((v) => !v)}
        >
          <Icon name={menuOpen ? "close" : "menu"} size={16} />
        </button>
        <Brand />
        <ThemeToggle />
      </header>
      <aside className="sidebar" aria-label="Main navigation">
        <Brand />
        <nav className="nav">
          {NAV.map((item) => (
            <NavLink key={item.to} to={item.to} className="nav-item">
              <Icon name={item.icon} size={15} />
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          {health.data ? (
            <div className="env" title={`${health.data.catalog} catalog · ${health.data.storage}`}>
              <span className={`dot ${health.data.status === "ok" ? "dot-ok" : "dot-bad"}`} />
              <span className="env-name">{health.data.project}</span>
              <span className="chip chip-sm">{health.data.mode}</span>
            </div>
          ) : health.error ? (
            <div className="env">
              <span className="dot dot-bad" />
              <span className="env-name">server unreachable</span>
            </div>
          ) : null}
          <div className="sidebar-actions">
            <ThemeToggle showLabel />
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
          </div>
          {health.data ? <div className="version">v{health.data.version}</div> : null}
        </div>
      </aside>
      <div className="scrim" onClick={() => setMenuOpen(false)} aria-hidden="true" />
      <main className="main">
        <Outlet />
      </main>
      <TokenDialog open={tokenOpen} onClose={() => setTokenOpen(false)} />
    </div>
  );
}
