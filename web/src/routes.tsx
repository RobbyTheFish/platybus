/* eslint-disable react-refresh/only-export-components -- the route table; its small route components stay private */
import { lazy, Suspense, type ReactNode } from "react";
import { createRoutesFromElements, Navigate, Route, useLocation } from "react-router";

import { useHub } from "./api/hooks/hub";
import { projectPath } from "./api/project";
import { PageHeader, Shell } from "./components/Layout";
import { Skeleton } from "./components/States";
import { AssistantPage } from "./pages/AssistantPage";
import { AssistantSettingsPage } from "./pages/AssistantSettingsPage";
import { CatalogPage } from "./pages/CatalogPage";
import { ConnectionsPage } from "./pages/ConnectionsPage";
import { CreateProjectPage } from "./pages/CreateProjectPage";
import { DashboardsPage } from "./pages/DashboardsPage";
import { DashboardView } from "./pages/DashboardView";
import { HomePage } from "./pages/HomePage";
import { IngestionJobEditor } from "./pages/IngestionJobEditor";
import { IngestionJobsPage } from "./pages/IngestionJobsPage";
import { MarketplacePage } from "./pages/MarketplacePage";
import { ModelDetailPage, ModelsPage } from "./pages/ModelsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PipelineDetailPage, PipelinesPage, RunDetailPage, RunsPage } from "./pages/PipelinesPage";
import { PluginsPage } from "./pages/PluginsPage";
import { ProjectScope } from "./pages/ProjectScope";
import { SampleDataPage } from "./pages/SampleDataPage";
import { SandboxPage } from "./pages/SandboxPage";
import { ServicesPage } from "./pages/ServicesPage";
import { SettingsPage } from "./pages/SettingsPage";
import { SkillsPage } from "./pages/SkillsPage";
import { StoresPage } from "./pages/StoresPage";
import { WebviewDashboard } from "./pages/WebviewDashboard";

// Monaco is large: the SQL editor and the file editor load on demand.
const SqlPage = lazy(() => import("./pages/SqlPage"));
const FilesPage = lazy(() => import("./pages/FilesPage"));

function Lazy({ children }: { children: ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="page">
          <Skeleton height={240} />
        </div>
      }
    >
      {children}
    </Suspense>
  );
}

function NotFound() {
  return (
    <div className="page">
      <PageHeader title="Page not found" subtitle="There is nothing at this address." />
    </div>
  );
}

/** `/`: the list of projects, or — on a single-project server — that project. */
function Home() {
  const hub = useHub();
  if (hub.data?.single && hub.data.default_project) {
    return <Navigate to={projectPath(hub.data.default_project)} replace />;
  }
  return <HomePage />;
}

/** Hub-level pages that make no sense on a single-project server. */
function HubOnly({ children }: { children: ReactNode }) {
  const hub = useHub();
  if (hub.data?.single) {
    return (
      <div className="page">
        <PageHeader
          title="Not available"
          subtitle="This server runs one project directly: projects cannot be created or deleted here."
        />
      </div>
    );
  }
  return <>{children}</>;
}

/**
 * Addresses of the old single-project UI (`/sql`, `/pipelines/x`...): sent to the same
 * page of the default project, when the hub has one.
 */
function LegacyRedirect() {
  const hub = useHub();
  const location = useLocation();
  if (hub.isLoading) return null;
  const target = hub.data?.default_project;
  if (!target) return <NotFound />;
  const renamed: Record<string, string> = { "/plugins": "/settings/plugins", "/connections": "/sources" };
  const sub = renamed[location.pathname] ?? location.pathname;
  return <Navigate to={`${projectPath(target, sub)}${location.search}`} replace />;
}

const LEGACY = ["sql", "catalog/*", "pipelines/*", "runs/*", "connections", "dashboards/*", "plugins"];

/**
 * Every address of the console. A data router (`createBrowserRouter`) runs them, so pages
 * can block in-app navigation (`useBlocker`), e.g. Files with unsaved changes.
 */
export const routes = createRoutesFromElements(
  <Route element={<Shell />}>
    <Route index element={<Home />} />
    <Route
      path="new"
      element={
        <HubOnly>
          <CreateProjectPage />
        </HubOnly>
      }
    />
    <Route path="sandbox" element={<SandboxPage />} />
    <Route path="services" element={<ServicesPage />} />
    <Route path="marketplace" element={<MarketplacePage />} />
    <Route path="p/:project" element={<ProjectScope />}>
      <Route index element={<OverviewPage />} />
      <Route path="sources" element={<ConnectionsPage />} />
      <Route path="ingestion" element={<IngestionJobsPage />} />
      <Route path="ingestion/new" element={<IngestionJobEditor />} />
      <Route path="ingestion/:name/edit" element={<IngestionJobEditor />} />
      <Route path="models" element={<ModelsPage />} />
      <Route path="models/:schema/:name" element={<ModelDetailPage />} />
      <Route path="pipelines" element={<PipelinesPage />} />
      <Route path="pipelines/:name" element={<PipelineDetailPage />} />
      <Route path="runs" element={<RunsPage />} />
      <Route path="runs/:id" element={<RunDetailPage />} />
      <Route path="stores" element={<StoresPage />} />
      <Route path="catalog" element={<CatalogPage />} />
      <Route path="catalog/:schema/:table" element={<CatalogPage />} />
      <Route
        path="sql"
        element={
          <Lazy>
            <SqlPage />
          </Lazy>
        }
      />
      <Route path="dashboards" element={<DashboardsPage />} />
      <Route path="dashboards/:id" element={<DashboardView />} />
      <Route path="dashboards/p/:provider/:id" element={<WebviewDashboard />} />
      {/* one route for the list and a conversation: a reply keeps streaming when a new chat gets its id */}
      <Route path="assistant/:conversation?" element={<AssistantPage />} />
      <Route path="skills" element={<SkillsPage />} />
      <Route path="data" element={<SampleDataPage />} />
      <Route
        path="files"
        element={
          <Lazy>
            <FilesPage />
          </Lazy>
        }
      />
      <Route path="settings" element={<SettingsPage />} />
      <Route path="settings/plugins" element={<PluginsPage />} />
      <Route path="settings/assistant" element={<AssistantSettingsPage />} />
      <Route path="*" element={<NotFound />} />
    </Route>
    {LEGACY.map((path) => (
      <Route key={path} path={path} element={<LegacyRedirect />} />
    ))}
    <Route path="*" element={<NotFound />} />
  </Route>,
);
