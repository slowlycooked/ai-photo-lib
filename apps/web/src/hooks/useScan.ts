import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/api";
import { queryKeys } from "@/api/queryKeys";
import type { ScanScheduleUpdate, StartScanOptions } from "@/api/projectScans";

export function useScanStatus(projectId: number | null) {
  return useQuery({
    queryKey: queryKeys.projectScanStatus(projectId),
    queryFn: ({ signal }) => api.projectScans.status(projectId!, signal),
    enabled: projectId !== null,
    refetchInterval: (query) => (query.state.data?.running ? 1500 : false),
    staleTime: 0,
  });
}

export function useScanSchedule(projectId: number | null) {
  return useQuery({
    queryKey: queryKeys.projectScanSchedule(projectId),
    queryFn: ({ signal }) => api.projectScans.schedule(projectId!, signal),
    enabled: projectId !== null,
  });
}

export function useUpdateScanSchedule(projectId: number | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ScanScheduleUpdate) => {
      if (projectId === null) return Promise.reject(new Error("No project selected"));
      return api.projectScans.updateSchedule(projectId, body);
    },
    onSuccess: (data) => {
      qc.setQueryData(queryKeys.projectScanSchedule(projectId), data);
    },
  });
}

export function useStartReindex(projectId: number | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (
      scope: "all" | "missing_metadata" | "missing_location" = "missing_metadata",
    ) => {
      if (projectId === null) return Promise.reject(new Error("No project selected"));
      return api.projectScans.reindex(projectId, scope);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.projectScanStatus(projectId) });
    },
    onSettled: () => {
      setTimeout(
        () => qc.invalidateQueries({ queryKey: queryKeys.photosBase(projectId) }),
        3000
      );
    },
  });
}

export function useStartScan(projectId: number | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (options: StartScanOptions) => {
      if (projectId === null) return Promise.reject(new Error("No project selected"));
      return api.projectScans.start(projectId, options);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.projectScanStatus(projectId) });
    },
    onSettled: () => {
      setTimeout(
        () => qc.invalidateQueries({ queryKey: queryKeys.photosBase(projectId) }),
        2000
      );
    },
  });
}

export function useScanState(projectId: number | null) {
  return useQuery({
    queryKey: queryKeys.projectScanState(projectId),
    queryFn: ({ signal }) => api.projectScans.state(projectId!, signal),
    enabled: projectId !== null,
  });
}

export function useResetScanState(projectId: number | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => {
      if (projectId === null) return Promise.reject(new Error("No project selected"));
      return api.projectScans.resetState(projectId);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.projectScanState(projectId) });
    },
  });
}

export function useCancelScan(projectId: number | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => {
      if (projectId === null) return Promise.reject(new Error("No project selected"));
      return api.projectScans.cancel(projectId);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.projectScanStatus(projectId) });
    },
  });
}
