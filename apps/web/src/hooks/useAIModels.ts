import { useQuery } from "@tanstack/react-query";
import { api } from "@/api";
import { queryKeys } from "@/api/queryKeys";

/**
 * The AI models a project runs with, as the server resolved them.
 *
 * No placeholder data on purpose: while another project is loading, this
 * project's rows stay empty instead of showing the previous project's models.
 * A late answer for a project that is no longer selected is dropped by the
 * query key.
 */
export function useProjectAIModels(projectId: number | null) {
  return useQuery({
    queryKey: queryKeys.projectAIModels(projectId),
    queryFn: ({ signal }) => api.projectSettings.effective(projectId!, signal),
    enabled: projectId != null,
    staleTime: 15_000,
    retry: 0,
  });
}

/** System defaults an unconfigured project inherits (admin only). */
export function useSystemAIModelDefaults(enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.systemAIModelDefaults(),
    queryFn: ({ signal }) => api.settings.getAIModelDefaults(signal),
    enabled,
    staleTime: 60_000,
    retry: 0,
  });
}
