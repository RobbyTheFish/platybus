import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { api } from "../client";
import type {
  DashboardDetail,
  DashboardSummary,
  FilterInput,
  FilterOptions,
  WidgetQueryResponse,
} from "../types";

export type FilterValues = Record<string, FilterInput>;

export const dashboardKeys = {
  list: ["dashboards"] as const,
  detail: (id: string) => ["dashboards", id] as const,
  widget: (id: string, widget: string, filters: FilterValues) =>
    ["dashboards", id, "widget", widget, filters] as const,
  options: (id: string, name: string) => ["dashboards", id, "options", name] as const,
};

export function useDashboards() {
  return useQuery({
    queryKey: dashboardKeys.list,
    queryFn: ({ signal }) => api<DashboardSummary[]>("/api/dashboards", { signal }),
  });
}

export function useDashboard(id: string | undefined) {
  return useQuery({
    queryKey: dashboardKeys.detail(id ?? ""),
    queryFn: ({ signal }) =>
      api<DashboardDetail>(`/api/dashboards/${encodeURIComponent(id ?? "")}`, { signal }),
    enabled: Boolean(id),
  });
}

export function queryWidget(
  dashboardId: string,
  widgetId: string,
  filters: FilterValues,
  force = false,
  signal?: AbortSignal,
): Promise<WidgetQueryResponse> {
  return api<WidgetQueryResponse>(
    `/api/dashboards/${encodeURIComponent(dashboardId)}/widgets/${encodeURIComponent(widgetId)}:query`,
    { body: { filters, force }, signal },
  );
}

export function useWidgetQuery(
  dashboardId: string,
  widgetId: string,
  filters: FilterValues,
  options: { enabled?: boolean; refreshMs?: number | null } = {},
) {
  return useQuery({
    queryKey: dashboardKeys.widget(dashboardId, widgetId, filters),
    queryFn: ({ signal }) => queryWidget(dashboardId, widgetId, filters, false, signal),
    enabled: options.enabled ?? true,
    refetchInterval: options.refreshMs ?? false,
    placeholderData: (previous) => previous,
  });
}

/** Re-run every widget of a dashboard bypassing the server cache. */
export function useForceRefresh(dashboardId: string) {
  const client = useQueryClient();
  return useCallback(
    async (widgetIds: string[], filters: FilterValues) => {
      await Promise.allSettled(
        widgetIds.map((widgetId) =>
          client.fetchQuery({
            queryKey: dashboardKeys.widget(dashboardId, widgetId, filters),
            queryFn: ({ signal }) => queryWidget(dashboardId, widgetId, filters, true, signal),
            staleTime: 0,
          }),
        ),
      );
    },
    [client, dashboardId],
  );
}

export function useFilterOptions(dashboardId: string, name: string, enabled: boolean) {
  return useQuery({
    queryKey: dashboardKeys.options(dashboardId, name),
    queryFn: ({ signal }) =>
      api<FilterOptions>(
        `/api/dashboards/${encodeURIComponent(dashboardId)}/filters/${encodeURIComponent(name)}/options`,
        { signal },
      ),
    enabled,
    staleTime: 60_000,
  });
}
