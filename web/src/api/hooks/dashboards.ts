import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { api } from "../client";
import { projectApi, projectKey, useProjectId } from "../project";
import type {
  DashboardDetail,
  DashboardSummary,
  FilterInput,
  FilterOptions,
  WidgetQueryResponse,
} from "../types";

export type FilterValues = Record<string, FilterInput>;

export const dashboardKeys = {
  list: (project: string) => projectKey(project, "dashboards"),
  detail: (project: string, id: string) => projectKey(project, "dashboards", id),
  widget: (project: string, id: string, widget: string, filters: FilterValues) =>
    projectKey(project, "dashboards", id, "widget", widget, filters),
  options: (project: string, id: string, name: string) => projectKey(project, "dashboards", id, "options", name),
};

export function useDashboards() {
  const project = useProjectId();
  return useQuery({
    queryKey: dashboardKeys.list(project),
    queryFn: ({ signal }) => api<DashboardSummary[]>(projectApi(project, "/dashboards"), { signal }),
  });
}

export function useDashboard(id: string | undefined) {
  const project = useProjectId();
  return useQuery({
    queryKey: dashboardKeys.detail(project, id ?? ""),
    queryFn: ({ signal }) =>
      api<DashboardDetail>(projectApi(project, `/dashboards/${encodeURIComponent(id ?? "")}`), { signal }),
    enabled: Boolean(id),
  });
}

export function queryWidget(
  project: string,
  dashboardId: string,
  widgetId: string,
  filters: FilterValues,
  force = false,
  signal?: AbortSignal,
): Promise<WidgetQueryResponse> {
  return api<WidgetQueryResponse>(
    projectApi(
      project,
      `/dashboards/${encodeURIComponent(dashboardId)}/widgets/${encodeURIComponent(widgetId)}:query`,
    ),
    { body: { filters, force }, signal },
  );
}

export function useWidgetQuery(
  dashboardId: string,
  widgetId: string,
  filters: FilterValues,
  options: { enabled?: boolean; refreshMs?: number | null } = {},
) {
  const project = useProjectId();
  return useQuery({
    queryKey: dashboardKeys.widget(project, dashboardId, widgetId, filters),
    queryFn: ({ signal }) => queryWidget(project, dashboardId, widgetId, filters, false, signal),
    enabled: options.enabled ?? true,
    refetchInterval: options.refreshMs ?? false,
    placeholderData: (previous) => previous,
  });
}

/** Re-run every widget of a dashboard bypassing the server cache. */
export function useForceRefresh(dashboardId: string) {
  const project = useProjectId();
  const client = useQueryClient();
  return useCallback(
    async (widgetIds: string[], filters: FilterValues) => {
      await Promise.allSettled(
        widgetIds.map((widgetId) =>
          client.fetchQuery({
            queryKey: dashboardKeys.widget(project, dashboardId, widgetId, filters),
            queryFn: ({ signal }) => queryWidget(project, dashboardId, widgetId, filters, true, signal),
            staleTime: 0,
          }),
        ),
      );
    },
    [client, project, dashboardId],
  );
}

export function useFilterOptions(dashboardId: string, name: string, enabled: boolean) {
  const project = useProjectId();
  return useQuery({
    queryKey: dashboardKeys.options(project, dashboardId, name),
    queryFn: ({ signal }) =>
      api<FilterOptions>(
        projectApi(
          project,
          `/dashboards/${encodeURIComponent(dashboardId)}/filters/${encodeURIComponent(name)}/options`,
        ),
        { signal },
      ),
    enabled,
    staleTime: 60_000,
  });
}
