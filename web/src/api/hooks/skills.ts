import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import { projectApi, projectKey, useProjectId } from "../project";
import type { MarketplaceSkill, Skill, SkillCreate, SkillDetail, SkillUpdate } from "../skills";

export const skillKeys = {
  marketplace: (project: string | null) => ["skills", "marketplace", project ?? ""] as const,
  list: (project: string) => projectKey(project, "skills"),
  detail: (project: string, name: string) => projectKey(project, "skills", name),
};

const skillPath = (project: string, name = "") =>
  projectApi(project, name ? `/skills/${encodeURIComponent(name)}` : "/skills");

/** Skills of the marketplace; `installed` refers to `project` when one is given. */
export function useMarketplace(project: string | null) {
  return useQuery({
    queryKey: skillKeys.marketplace(project),
    queryFn: ({ signal }) =>
      api<MarketplaceSkill[]>("/api/skills/marketplace", { query: { project }, signal }),
  });
}

export function useSkills() {
  const project = useProjectId();
  return useQuery({
    queryKey: skillKeys.list(project),
    queryFn: ({ signal }) => api<Skill[]>(skillPath(project), { signal }),
  });
}

export function useSkill(name: string | null) {
  const project = useProjectId();
  return useQuery({
    queryKey: skillKeys.detail(project, name ?? ""),
    queryFn: ({ signal }) => api<SkillDetail>(skillPath(project, name ?? ""), { signal }),
    enabled: Boolean(name),
    staleTime: 0,
  });
}

/** Install from the marketplace or create a custom skill, in any project (hub pages too). */
export function useInstallSkill(fixedProject?: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ project, ...body }: SkillCreate & { project?: string }) =>
      api<SkillDetail>(skillPath(project ?? fixedProject ?? ""), { method: "POST", body }),
    onSuccess: (_, { project }) => {
      const id = project ?? fixedProject ?? "";
      void client.invalidateQueries({ queryKey: skillKeys.list(id) });
      void client.invalidateQueries({ queryKey: ["skills", "marketplace"] });
    },
  });
}

export function useUpdateSkill() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, ...body }: SkillUpdate & { name: string }) =>
      api<Skill>(skillPath(project, name), { method: "PATCH", body }),
    onSuccess: (skill, { content }) => {
      client.setQueryData<Skill[]>(skillKeys.list(project), (list) =>
        list?.map((s) => (s.name === skill.name ? { ...s, ...skill } : s)),
      );
      if (content !== undefined) void client.invalidateQueries({ queryKey: skillKeys.detail(project, skill.name) });
    },
  });
}

export function useRemoveSkill() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => api<void>(skillPath(project, name), { method: "DELETE" }),
    onSuccess: (_, name) => {
      client.setQueryData<Skill[]>(skillKeys.list(project), (list) => list?.filter((s) => s.name !== name));
      client.removeQueries({ queryKey: skillKeys.detail(project, name) });
      void client.invalidateQueries({ queryKey: ["skills", "marketplace"] });
    },
  });
}
