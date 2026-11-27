import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type {
  AssistantConfig,
  AssistantConfigUpdate,
  AssistantProvider,
  AssistantTestResult,
  Conversation,
  ConversationSummary,
  McpInfo,
} from "../assistant";
import { api, apiResponse } from "../client";
import { projectApi, projectKey, useProjectId } from "../project";

export const assistantKeys = {
  providers: ["assistant", "providers"] as const,
  config: (project: string) => projectKey(project, "assistant", "config"),
  mcp: (project: string) => projectKey(project, "assistant", "mcp"),
  conversations: (project: string) => projectKey(project, "assistant", "conversations"),
  conversation: (project: string, id: string) => projectKey(project, "assistant", "conversations", id),
};

const conversationsPath = (project: string, sub = "") => projectApi(project, `/assistant/conversations${sub}`);

export function useAssistantProviders() {
  return useQuery({
    queryKey: assistantKeys.providers,
    queryFn: ({ signal }) => api<AssistantProvider[]>("/api/assistant/providers", { signal }),
    staleTime: 60_000,
  });
}

export function useAssistantConfig() {
  const project = useProjectId();
  return useQuery({
    queryKey: assistantKeys.config(project),
    queryFn: ({ signal }) => api<AssistantConfig>(projectApi(project, "/assistant/config"), { signal }),
  });
}

export function useSaveAssistantConfig() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: AssistantConfigUpdate) =>
      api<AssistantConfig>(projectApi(project, "/assistant/config"), { method: "PUT", body }),
    onSuccess: (config) => client.setQueryData(assistantKeys.config(project), config),
  });
}

export function useTestAssistant() {
  const project = useProjectId();
  return useMutation({
    mutationFn: () => api<AssistantTestResult>(projectApi(project, "/assistant/config:test"), { method: "POST", body: {} }),
  });
}

export function useMcpInfo() {
  const project = useProjectId();
  return useQuery({
    queryKey: assistantKeys.mcp(project),
    queryFn: ({ signal }) => api<McpInfo>(projectApi(project, "/assistant/mcp"), { signal }),
    staleTime: 60_000,
  });
}

export function useConversations() {
  const project = useProjectId();
  return useQuery({
    queryKey: assistantKeys.conversations(project),
    queryFn: ({ signal }) => api<ConversationSummary[]>(conversationsPath(project), { signal }),
  });
}

export function useConversation(id: string | null) {
  const project = useProjectId();
  return useQuery({
    queryKey: assistantKeys.conversation(project, id ?? ""),
    queryFn: ({ signal }) =>
      api<Conversation>(conversationsPath(project, `/${encodeURIComponent(id ?? "")}`), { signal }),
    enabled: Boolean(id),
  });
}

export function useCreateConversation() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (title?: string) =>
      api<ConversationSummary>(conversationsPath(project), { method: "POST", body: title ? { title } : {} }),
    onSuccess: () => client.invalidateQueries({ queryKey: assistantKeys.conversations(project) }),
  });
}

export function useRenameConversation() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) =>
      api<ConversationSummary>(conversationsPath(project, `/${encodeURIComponent(id)}`), {
        method: "PATCH",
        body: { title },
      }),
    onSuccess: (summary) => {
      client.setQueryData<ConversationSummary[]>(assistantKeys.conversations(project), (list) =>
        list?.map((c) => (c.id === summary.id ? summary : c)),
      );
      client.setQueryData<Conversation>(assistantKeys.conversation(project, summary.id), (c) =>
        c ? { ...c, title: summary.title } : c,
      );
    },
  });
}

export function useDeleteConversation() {
  const project = useProjectId();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      api<void>(conversationsPath(project, `/${encodeURIComponent(id)}`), { method: "DELETE" }),
    onSuccess: (_, id) => {
      client.setQueryData<ConversationSummary[]>(assistantKeys.conversations(project), (list) =>
        list?.filter((c) => c.id !== id),
      );
      client.removeQueries({ queryKey: assistantKeys.conversation(project, id) });
    },
  });
}

/** Start a reply: resolves with the `text/event-stream` response (errors as `ApiError`). */
export function postMessage(project: string, conversation: string, content: string, signal: AbortSignal) {
  return apiResponse(conversationsPath(project, `/${encodeURIComponent(conversation)}/messages`), {
    method: "POST",
    body: { content },
    accept: "text/event-stream",
    signal,
  });
}
