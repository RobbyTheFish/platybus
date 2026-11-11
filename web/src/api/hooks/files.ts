import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import { projectApi, projectKey, useProjectId } from "../project";
import type { FileContent, FileEntry, FileWrite } from "../types";
import { hubKeys } from "./hub";

export const fileKeys = {
  all: (project: string) => projectKey(project, "files"),
  tree: (project: string) => projectKey(project, "files", "tree"),
  content: (project: string, path: string) => projectKey(project, "files", "content", path),
};

/** Every editable file of the project (recursive, folders first). */
export function useFileTree() {
  const project = useProjectId();
  return useQuery({
    queryKey: fileKeys.tree(project),
    queryFn: ({ signal }) =>
      api<FileEntry[]>(projectApi(project, "/files"), { query: { recursive: true }, signal }),
  });
}

export function useFileContent(path: string | null) {
  const project = useProjectId();
  return useQuery({
    queryKey: fileKeys.content(project, path ?? ""),
    queryFn: ({ signal }) =>
      api<FileContent>(projectApi(project, "/files/content"), { query: { path: path ?? "" }, signal }),
    enabled: path !== null,
    // the editor owns the buffer: never replace it behind the user's back
    staleTime: Infinity,
    gcTime: 0,
  });
}

/** Files are the project's code: a save can change pipelines, models, stores, sources. */
function useInvalidateAfterFileChange() {
  const project = useProjectId();
  const client = useQueryClient();
  return (path: string) => {
    void client.invalidateQueries({
      queryKey: hubKeys.projectRoot(project),
      // open editor buffers stay as they are
      predicate: (query) => !(query.queryKey[2] === "files" && query.queryKey[3] === "content"),
    });
    if (path === "platybus.yml") void client.invalidateQueries({ queryKey: hubKeys.projects });
  };
}

export function useSaveFile() {
  const project = useProjectId();
  const client = useQueryClient();
  const invalidate = useInvalidateAfterFileChange();
  return useMutation({
    mutationFn: (body: FileWrite) =>
      api<FileContent>(projectApi(project, "/files/content"), { method: "PUT", body }),
    onSuccess: (saved) => {
      client.setQueryData(fileKeys.content(project, saved.path), saved);
      invalidate(saved.path);
    },
  });
}

export function useDeleteFile() {
  const project = useProjectId();
  const client = useQueryClient();
  const invalidate = useInvalidateAfterFileChange();
  return useMutation({
    mutationFn: (path: string) =>
      api<void>(projectApi(project, "/files/content"), { method: "DELETE", query: { path } }),
    onSuccess: (_, path) => {
      client.removeQueries({ queryKey: fileKeys.content(project, path) });
      invalidate(path);
    },
  });
}
