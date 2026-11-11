import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import { projectApi, projectKey, useProjectId } from "../project";
import type { Store, StoreCheck, StoreCreate } from "../types";
import { hubKeys } from "./hub";

export const storeKeys = {
  list: (project: string) => projectKey(project, "stores"),
};

export function useStores() {
  const project = useProjectId();
  return useQuery({
    queryKey: storeKeys.list(project),
    queryFn: ({ signal }) => api<Store[]>(projectApi(project, "/stores"), { signal }),
  });
}

/** A change of stores changes what the project is: refresh everything cached for it. */
function useInvalidateProject() {
  const project = useProjectId();
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: hubKeys.projectRoot(project) });
    void client.invalidateQueries({ queryKey: hubKeys.projects });
  };
}

export function useAddStore() {
  const project = useProjectId();
  const invalidate = useInvalidateProject();
  return useMutation({
    mutationFn: (body: StoreCreate) => api<Store>(projectApi(project, "/stores"), { method: "POST", body }),
    onSuccess: invalidate,
  });
}

export function useTestStore() {
  const project = useProjectId();
  return useMutation({
    mutationFn: (name: string) =>
      api<StoreCheck>(projectApi(project, `/stores/${encodeURIComponent(name)}:test`), { method: "POST" }),
  });
}

export function useSetDefaultStore() {
  const project = useProjectId();
  const invalidate = useInvalidateProject();
  return useMutation({
    mutationFn: (name: string) =>
      api<Store[]>(projectApi(project, `/stores/${encodeURIComponent(name)}:set-default`), { method: "POST" }),
    onSuccess: invalidate,
  });
}

export function useRemoveStore() {
  const project = useProjectId();
  const invalidate = useInvalidateProject();
  return useMutation({
    mutationFn: (name: string) =>
      api<void>(projectApi(project, `/stores/${encodeURIComponent(name)}`), { method: "DELETE" }),
    onSuccess: invalidate,
  });
}
