import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type {
  DashboardEntry,
  DashboardProvider,
  PluginInfo,
  PluginSelection,
  PluginSettings,
} from "../types";
import { dashboardKeys } from "./dashboards";
import { pipelineKeys } from "./pipelines";

export const pluginKeys = {
  list: ["plugins"] as const,
  selection: ["plugin-selection"] as const,
  providers: ["dashboard-providers"] as const,
  providerDashboards: (name: string) => ["dashboard-providers", name, "dashboards"] as const,
};

export function usePlugins() {
  return useQuery({
    queryKey: pluginKeys.list,
    queryFn: ({ signal }) => api<PluginInfo[]>("/api/plugins", { signal }),
  });
}

export function usePluginSelection() {
  return useQuery({
    queryKey: pluginKeys.selection,
    queryFn: ({ signal }) => api<PluginSelection>("/api/plugin-selection", { signal }),
  });
}

/** Everything that depends on which plugins are active or how they are configured. */
function useInvalidatePlugins() {
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: pluginKeys.list });
    void client.invalidateQueries({ queryKey: pluginKeys.selection });
    void client.invalidateQueries({ queryKey: pluginKeys.providers });
    void client.invalidateQueries({ queryKey: dashboardKeys.list });
    void client.invalidateQueries({ queryKey: pipelineKeys.list });
  };
}

export function useSetPluginSelection() {
  const invalidate = useInvalidatePlugins();
  return useMutation({
    mutationFn: (body: PluginSelection) =>
      api<PluginSelection>("/api/plugin-selection", { method: "PUT", body }),
    onSuccess: invalidate,
  });
}

export function useSavePluginSettings() {
  const client = useQueryClient();
  const invalidate = useInvalidatePlugins();
  return useMutation({
    mutationFn: ({ name, settings }: { name: string; settings: PluginSettings }) =>
      api<PluginInfo>(`/api/plugins/${encodeURIComponent(name)}/settings`, {
        method: "PUT",
        body: { settings },
      }),
    onSuccess: (plugin) => {
      // show the stored settings at once; the refetch below confirms them
      client.setQueryData<PluginInfo[]>(pluginKeys.list, (list) =>
        list?.map((p) => (p.name === plugin.name ? plugin : p)),
      );
      invalidate();
    },
  });
}

/** Dashboard providers enabled for the project (native and web views). */
export function useDashboardProviders() {
  return useQuery({
    queryKey: pluginKeys.providers,
    queryFn: ({ signal }) => api<DashboardProvider[]>("/api/dashboard-providers", { signal }),
  });
}

export function useProviderDashboards(name: string | undefined, enabled = true) {
  return useQuery({
    queryKey: pluginKeys.providerDashboards(name ?? ""),
    queryFn: ({ signal }) =>
      api<DashboardEntry[]>(`/api/dashboard-providers/${encodeURIComponent(name ?? "")}/dashboards`, {
        signal,
      }),
    enabled: Boolean(name) && enabled,
  });
}
