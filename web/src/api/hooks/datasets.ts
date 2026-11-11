import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import { projectApi, useProjectId } from "../project";
import type { DatasetLoadRequest, DatasetResult } from "../types";
import { catalogKeys } from "./catalog";

/** Load a sample dataset into the project's primary store. */
export function useLoadDataset() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, request }: { name: string; request: DatasetLoadRequest }) =>
      api<DatasetResult>(projectApi(project, `/datasets/${encodeURIComponent(name)}:load`), {
        method: "POST",
        body: request,
      }),
    onSuccess: () => void client.invalidateQueries({ queryKey: catalogKeys.all(project) }),
  });
}
