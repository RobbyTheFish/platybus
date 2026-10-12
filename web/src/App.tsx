import { QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";

import { createQueryClient } from "./api/queryClient";
import { Layout, PageHeader } from "./components/Layout";
import { Skeleton } from "./components/States";
import { CatalogPage } from "./pages/CatalogPage";
import { ConnectionsPage } from "./pages/ConnectionsPage";
import { DashboardsPage } from "./pages/DashboardsPage";
import { DashboardView } from "./pages/DashboardView";
import { PluginsPage } from "./pages/PluginsPage";
import { PipelineDetailPage, PipelinesPage, RunDetailPage } from "./pages/PipelinesPage";
import { WebviewDashboard } from "./pages/WebviewDashboard";
import { ThemeProvider } from "./theme/ThemeProvider";

// Monaco is large: load the SQL editor page on demand.
const SqlPage = lazy(() => import("./pages/SqlPage"));

function NotFound() {
  return (
    <div className="page">
      <PageHeader title="Page not found" subtitle="There is nothing at this address." />
    </div>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Navigate to="/dashboards" replace />} />
        <Route path="dashboards" element={<DashboardsPage />} />
        <Route path="dashboards/:id" element={<DashboardView />} />
        <Route path="dashboards/p/:provider/:id" element={<WebviewDashboard />} />
        <Route path="catalog" element={<CatalogPage />} />
        <Route path="catalog/:schema/:table" element={<CatalogPage />} />
        <Route
          path="sql"
          element={
            <Suspense
              fallback={
                <div className="page">
                  <Skeleton height={240} />
                </div>
              }
            >
              <SqlPage />
            </Suspense>
          }
        />
        <Route path="pipelines" element={<PipelinesPage />} />
        <Route path="pipelines/:name" element={<PipelineDetailPage />} />
        <Route path="runs/:id" element={<RunDetailPage />} />
        <Route path="connections" element={<ConnectionsPage />} />
        <Route path="plugins" element={<PluginsPage />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

const queryClient = createQueryClient();

export function App() {
  return (
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
}
