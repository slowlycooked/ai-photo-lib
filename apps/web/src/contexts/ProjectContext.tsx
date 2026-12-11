import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Project } from "@/api";
import { queryKeys } from "@/api/queryKeys";

const STORAGE_KEY = "ai-photo-lib:current-project-id";

function readStoredProjectId() {
  if (typeof localStorage === "undefined" || typeof localStorage.getItem !== "function") {
    return null;
  }

  const stored = localStorage.getItem(STORAGE_KEY);
  return stored ? Number(stored) : null;
}

function writeStoredProjectId(projectId: number) {
  if (typeof localStorage === "undefined" || typeof localStorage.setItem !== "function") {
    return;
  }

  localStorage.setItem(STORAGE_KEY, String(projectId));
}

function clearStoredProjectId() {
  if (typeof localStorage === "undefined" || typeof localStorage.removeItem !== "function") {
    return;
  }

  localStorage.removeItem(STORAGE_KEY);
}

interface ProjectContextValue {
  projects: Project[];
  isLoading: boolean;
  currentProjectId: number | null;
  currentProject: Project | null;
  setCurrentProjectId: (id: number) => void;
}

const ProjectContext = createContext<ProjectContextValue>({
  projects: [],
  isLoading: true,
  currentProjectId: null,
  currentProject: null,
  setCurrentProjectId: () => {},
});

export function ProjectProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: queryKeys.projects(),
    queryFn: api.projectCore.list,
    refetchInterval: 30_000,
    refetchIntervalInBackground: true,
    staleTime: 60_000,
  });

  const projects = data?.items ?? [];

  const initialProjectId = useRef<number | null>(readStoredProjectId());
  const [currentProjectId, setCurrentProjectIdState] = useState<number | null>(initialProjectId.current);

  // 同步 ref，供切换项目时判断是否真的变化
  useEffect(() => {
    initialProjectId.current = currentProjectId;
  }, [currentProjectId]);

  // Auto-select: restore from localStorage (if valid) or pick the default project
  useEffect(() => {
    if (!projects.length) {
      setCurrentProjectIdState(null);
      clearStoredProjectId();
      return;
    }

    const storedId = currentProjectId;
    const isValid = storedId !== null && projects.some((p) => p.id === storedId);
    if (isValid) return;

    // Fall back to the default project, then the first project
    const defaultProject = projects.find((p) => p.is_default) ?? projects[0];
    if (defaultProject) {
      setCurrentProjectIdState(defaultProject.id);
      writeStoredProjectId(defaultProject.id);
    }
  }, [projects]); // eslint-disable-line react-hooks/exhaustive-deps

  const setCurrentProjectId = useCallback(
    (id: number) => {
      if (initialProjectId.current === id) return;
      // 项目切换必须隔离：取消在途请求并清掉项目作用域缓存，
      // 只保留全局项目列表，避免旧项目响应覆盖新项目数据。
      void queryClient.cancelQueries();
      queryClient.removeQueries({
        predicate: (query) => query.queryKey[0] !== "projects",
      });
      initialProjectId.current = id;
      setCurrentProjectIdState(id);
      writeStoredProjectId(id);
    },
    [queryClient],
  );

  const currentProject =
    projects.find((p) => p.id === currentProjectId) ?? null;

  return (
    <ProjectContext.Provider
      value={{
        projects,
        isLoading,
        currentProjectId,
        currentProject,
        setCurrentProjectId,
      }}
    >
      {children}
    </ProjectContext.Provider>
  );
}

export function useProjectContext() {
  return useContext(ProjectContext);
}
