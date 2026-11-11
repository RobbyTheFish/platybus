import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import { projectApi, projectKey, useProjectId } from "../project";
import type {
  DashboardEntry,
  DashboardProvider,
  PluginInfo,
  PluginSelection,
  PluginSettings,
} from "../types";
import { dashboardKeys } from "./dashboards";
import { hubKeys } from "./hub";
import { pipelineKeys } from "./pipelines";

export const pluginKeys = {
  list: (project: string) => projectKey(project, "plugins"),
  selection: (project: string) => projectKey(project, "plugin-selection"),
  providers: (project: string) => projectKey(project, "dashboard-providers"),
  providerDashboards: (project: string, name: string) =>
    projectKey(project, "dashboard-providers", name, "dashboards"),
};

export function usePlugins() {
  const project = useProjectId();
  return useQuery({
    queryKey: pluginKeys.list(project),
    queryFn: ({ signal }) => api<PluginInfo[]>(projectApi(project, "/plugins"), { signal }),
  });
}

export function usePluginSelection() {
  const project = useProjectId();
  return useQuery({
    queryKey: pluginKeys.selection(project),
    queryFn: ({ signal }) => api<PluginSelection>(projectApi(project, "/plugin-selection"), { signal }),
  });
}

/** Everything that depends on which plugins are active or how they are configured. */
function useInvalidatePlugins() {
  const project = useProjectId();
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: pluginKeys.list(project) });
    void client.invalidateQueries({ queryKey: pluginKeys.selection(project) });
    void client.invalidateQueries({ queryKey: pluginKeys.providers(project) });
    void client.invalidateQueries({ queryKey: dashboardKeys.list(project) });
    void client.invalidateQueries({ queryKey: pipelineKeys.list(project) });
    void client.invalidateQueries({ queryKey: pipelineKeys.models(project) });
    void client.invalidateQueries({ queryKey: hubKeys.project(project) });
    void client.invalidateQueries({ queryKey: hubKeys.projects });
  };
}

export function useSetPluginSelection() {
  const project = useProjectId();
  const invalidate = useInvalidatePlugins();
  return useMutation({
    mutationFn: (body: PluginSelection) =>
      api<PluginSelection>(projectApi(project, "/plugin-selection"), { method: "PUT", body }),
    onSuccess: invalidate,
  });
}

export function useSavePluginSettings() {
  const project = useProjectId();
  const client = useQueryClient();
  const invalidate = useInvalidatePlugins();
  return useMutation({
    mutationFn: ({ name, settings }: { name: string; settings: PluginSettings }) =>
      api<PluginInfo>(projectApi(project, `/plugins/${encodeURIComponent(name)}/settings`), {
        method: "PUT",
        body: { settings },
      }),
    onSuccess: (plugin) => {
      // show the stored settings at once; the refetch below confirms them
      client.setQueryData<PluginInfo[]>(pluginKeys.list(project), (list) =>
        list?.map((p) => (p.name === plugin.name ? plugin : p)),
      );
      invalidate();
    },
  });
}

/** Dashboard providers enabled for the project (native and web views). */
export function useDashboardProviders() {
  const project = useProjectId();
  return useQuery({
    queryKey: pluginKeys.providers(project),
    queryFn: ({ signal }) => api<DashboardProvider[]>(projectApi(project, "/dashboard-providers"), { signal }),
  });
}

export function useProviderDashboards(name: string | undefined, enabled = true) {
  const project = useProjectId();
  return useQuery({
    queryKey: pluginKeys.providerDashboards(project, name ?? ""),
    queryFn: ({ signal }) =>
      api<DashboardEntry[]>(
        projectApi(project, `/dashboard-providers/${encodeURIComponent(name ?? "")}/dashboards`),
        { signal },
      ),
    enabled: Boolean(name) && enabled,
  });
}
