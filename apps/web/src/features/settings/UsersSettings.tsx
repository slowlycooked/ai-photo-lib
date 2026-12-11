import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Check, Loader2, Plus, Trash2 } from "lucide-react";
import { api, type SystemRole } from "@/api";
import { useProjects } from "@/hooks/useProjects";
import { useAuth } from "@/contexts/AuthContext";
import { SettingsCard } from "@/components/settings/SettingsCard";

export function UsersManagementCard() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const auth = useAuth();
  const { data: projectsData } = useProjects();
  const { data, isLoading, isError } = useQuery({
    queryKey: ["admin-users"],
    queryFn: api.admin.listUsers,
    staleTime: 30_000,
  });
  const [selectedAccessUserId, setSelectedAccessUserId] = useState<number | null>(null);
  const [form, setForm] = useState({
    username: "",
    password: "",
    display_name: "",
    role: "viewer" as SystemRole,
  });

  const createMutation = useMutation({
    mutationFn: () =>
      api.admin.createUser({
        username: form.username.trim(),
        password: form.password,
        display_name: form.display_name.trim() || null,
        role: form.role,
        status: "active",
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin-users"] });
      setForm({ username: "", password: "", display_name: "", role: "viewer" });
    },
  });
  const updateMutation = useMutation({
    mutationFn: ({ userId, role, status }: { userId: number; role?: SystemRole; status?: string }) =>
      api.admin.updateUser(userId, { role, status }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["admin-users"] }),
  });
  const deleteMutation = useMutation({
    mutationFn: (userId: number) => api.admin.deleteUser(userId),
    onSuccess: async (_data, userId) => {
      await queryClient.invalidateQueries({ queryKey: ["admin-users"] });
      if (selectedAccessUserId === userId) {
        setSelectedAccessUserId(null);
      }
      if (auth.session?.user_id === userId) {
        await auth.logout();
        navigate("/login", { replace: true });
      }
    },
  });

  const { data: selectedAccessData, isLoading: accessLoading, isError: accessError } = useQuery({
    queryKey: ["user-project-access", selectedAccessUserId],
    queryFn: () => api.admin.listUserProjectAccess(selectedAccessUserId!),
    enabled: selectedAccessUserId != null,
    staleTime: 30_000,
  });

  const projectAccessMutation = useMutation({
    mutationFn: ({ projectId, projectRole }: { projectId: number; projectRole: "viewer" | "manager" }) =>
      api.admin.upsertUserProjectAccess(selectedAccessUserId!, projectId, { project_role: projectRole }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["user-project-access", selectedAccessUserId] });
      queryClient.invalidateQueries({ queryKey: ["admin-users"] });
    },
  });

  const projectAccessDeleteMutation = useMutation({
    mutationFn: (projectId: number) => api.admin.deleteUserProjectAccess(selectedAccessUserId!, projectId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["user-project-access", selectedAccessUserId] });
      queryClient.invalidateQueries({ queryKey: ["admin-users"] });
    },
  });

  const selectedAccessUser = data?.items.find((user) => user.id === selectedAccessUserId) ?? null;
  const selectedAccessMap = useMemo(
    () => new Map((selectedAccessData?.items ?? []).map((item) => [item.project_id, item])),
    [selectedAccessData],
  );

  return (
    <SettingsCard title="用户管理">
      <div className="py-4 space-y-4">
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1fr)_160px_auto]">
          <input
            value={form.username}
            onChange={(e) => setForm((x) => ({ ...x, username: e.target.value }))}
            placeholder="用户名"
            className="min-w-0 px-3 py-2 text-body-sm bg-surface-card border border-hairline rounded-md"
          />
          <input
            value={form.display_name}
            onChange={(e) => setForm((x) => ({ ...x, display_name: e.target.value }))}
            placeholder="显示名"
            className="min-w-0 px-3 py-2 text-body-sm bg-surface-card border border-hairline rounded-md"
          />
          <input
            type="password"
            value={form.password}
            onChange={(e) => setForm((x) => ({ ...x, password: e.target.value }))}
            placeholder="初始密码"
            className="min-w-0 px-3 py-2 text-body-sm bg-surface-card border border-hairline rounded-md"
          />
          <select
            value={form.role}
            onChange={(e) => setForm((x) => ({ ...x, role: e.target.value as SystemRole }))}
            className="min-w-0 px-3 py-2 text-body-sm bg-surface-card border border-hairline rounded-md"
          >
            <option value="viewer">只读用户</option>
            <option value="project_manager">项目管理员</option>
            <option value="admin">系统管理员</option>
          </select>
          <button
            onClick={() => createMutation.mutate()}
            disabled={createMutation.isPending || !form.username.trim() || form.password.length < 6}
            className="inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-md bg-primary text-white text-btn-sm font-bold disabled:opacity-50"
          >
            {createMutation.isPending ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Plus className="w-3.5 h-3.5" />}
            新建
          </button>
        </div>

        {createMutation.isError && (
          <p className="text-caption-sm text-danger">创建失败：{(createMutation.error as Error).message}</p>
        )}
        {deleteMutation.isError && (
          <p className="text-caption-sm text-danger">删除失败：{(deleteMutation.error as Error).message}</p>
        )}

        {isLoading && <div className="py-6 text-body-sm text-mute">加载用户中…</div>}
        {isError && <div className="py-6 text-body-sm text-danger">无法加载用户列表</div>}
        {data && (
          <div className="overflow-x-auto rounded-md border border-hairline">
            <table className="min-w-full text-body-sm">
              <thead className="bg-secondary-bg text-mute">
                <tr>
                  <th className="px-3 py-2 text-left">用户</th>
                  <th className="px-3 py-2 text-left">角色</th>
                  <th className="px-3 py-2 text-left">状态</th>
                  <th className="px-3 py-2 text-left">操作</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((user) => (
                  <tr key={user.id} className="border-t border-hairline">
                    <td className="px-3 py-2">
                      <div className="font-medium text-ink">{user.username}</div>
                      <div className="text-caption-sm text-mute">{user.display_name || "-"}</div>
                    </td>
                    <td className="px-3 py-2">
                      <select
                        value={user.role}
                        onChange={(e) =>
                          updateMutation.mutate({ userId: user.id, role: e.target.value as SystemRole })
                        }
                        className="px-2 py-1 rounded-md border border-hairline bg-surface-card"
                      >
                        <option value="viewer">只读用户</option>
                        <option value="project_manager">项目管理员</option>
                        <option value="admin">系统管理员</option>
                      </select>
                    </td>
                    <td className="px-3 py-2 text-mute">{USER_STATUS_LABELS[user.status] ?? user.status}</td>
                    <td className="px-3 py-2">
                      <div className="flex items-center gap-2">
                        <button
                          onClick={() =>
                            updateMutation.mutate({
                              userId: user.id,
                              status: user.status === "active" ? "disabled" : "active",
                            })
                          }
                          className="px-2.5 py-1 rounded-md border border-hairline hover:bg-secondary-bg"
                        >
                          {user.status === "active" ? "禁用" : "启用"}
                        </button>
                        <button
                          onClick={() => {
                            if (!window.confirm(`确定删除用户“${user.username}”吗？此操作不可恢复。`)) {
                              return;
                            }
                            deleteMutation.mutate(user.id);
                          }}
                          disabled={deleteMutation.isPending}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border border-danger/30 text-danger hover:bg-danger/10 disabled:opacity-50"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                          删除
                        </button>
                        <button
                          onClick={() => setSelectedAccessUserId(user.id)}
                          className="px-2.5 py-1 rounded-md border border-hairline hover:bg-secondary-bg"
                        >
                          项目权限
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <SettingsCard title="按用户配置项目权限">
          <div className="py-4 space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-[1fr_auto] gap-2 items-end">
              <div>
                <label className="block text-caption-sm text-mute mb-1">选择用户</label>
                <select
                  value={selectedAccessUserId ?? ""}
                  onChange={(e) => setSelectedAccessUserId(e.target.value ? Number(e.target.value) : null)}
                  className="w-full px-3 py-2 text-body-sm bg-surface-card border border-hairline rounded-md"
                >
                  <option value="">请选择一个用户</option>
                  {(data?.items ?? []).map((user) => (
                    <option key={user.id} value={user.id}>
                      {user.username}（{SYSTEM_ROLE_LABELS[user.role] ?? user.role}）
                    </option>
                  ))}
                </select>
              </div>
              <div className="text-caption-sm text-mute">查看=可见项目，管理=可见并可配置该项目成员</div>
            </div>

            {!selectedAccessUser && <div className="text-body-sm text-mute">选择一个用户后，可以为他配置可查看的项目。</div>}

            {selectedAccessUser && accessLoading && <div className="text-body-sm text-mute">加载项目权限中…</div>}
            {selectedAccessUser && accessError && <div className="text-body-sm text-danger">无法加载项目权限</div>}

            {selectedAccessUser && projectsData && (
              <div className="overflow-hidden rounded-md border border-hairline">
                {projectsData.items.map((project) => {
                  const access = selectedAccessMap.get(project.id);
                  return (
                    <div key={project.id} className="flex flex-col gap-3 border-b border-hairline px-3 py-3 last:border-0 md:flex-row md:items-center md:justify-between">
                      <div>
                        <div className="text-body-sm font-medium text-ink">{project.name}</div>
                        <div className="text-caption-sm text-mute">{project.description || "未填写描述"}</div>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-caption-sm text-mute rounded border border-hairline px-2 py-1">
                          {access ? `当前：${PROJECT_ROLE_LABELS[access.project_role] ?? access.project_role}` : "未授权"}
                        </span>
                        <button
                          onClick={() => projectAccessMutation.mutate({ projectId: project.id, projectRole: "viewer" })}
                          disabled={projectAccessMutation.isPending}
                          className="px-2.5 py-1 rounded-md border border-hairline hover:bg-secondary-bg disabled:opacity-50"
                        >
                          查看
                        </button>
                        <button
                          onClick={() => projectAccessMutation.mutate({ projectId: project.id, projectRole: "manager" })}
                          disabled={projectAccessMutation.isPending}
                          className="px-2.5 py-1 rounded-md border border-hairline hover:bg-secondary-bg disabled:opacity-50"
                        >
                          管理
                        </button>
                        <button
                          onClick={() => projectAccessDeleteMutation.mutate(project.id)}
                          disabled={projectAccessDeleteMutation.isPending || !access}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border border-danger/30 text-danger hover:bg-danger/10 disabled:opacity-50"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                          移除
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </SettingsCard>
      </div>
    </SettingsCard>
  );
}

const SYSTEM_ROLE_LABELS: Record<SystemRole, string> = {
  viewer: "只读用户",
  project_manager: "项目管理员",
  admin: "系统管理员",
};

const PROJECT_ROLE_LABELS: Record<"viewer" | "manager", string> = {
  viewer: "只读",
  manager: "管理员",
};

const USER_STATUS_LABELS: Record<string, string> = {
  active: "正常",
  disabled: "已禁用",
};

export function ProjectMembersCard({ projectId }: { projectId: number | null }) {
  const queryClient = useQueryClient();
  const { data: usersData } = useQuery({
    queryKey: ["admin-users"],
    queryFn: api.admin.listUsers,
    staleTime: 30_000,
  });
  const { data, isLoading, isError } = useQuery({
    queryKey: ["project-members", projectId],
    queryFn: () => api.admin.listProjectMembers(projectId!),
    enabled: projectId != null,
    staleTime: 30_000,
  });
  const [selectedUserId, setSelectedUserId] = useState<number | "">("");
  const [projectRole, setProjectRole] = useState<"manager" | "viewer">("viewer");

  const upsertMutation = useMutation({
    mutationFn: () => api.admin.upsertProjectMember(projectId!, Number(selectedUserId), projectRole),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["project-members", projectId] });
      setSelectedUserId("");
      setProjectRole("viewer");
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (userId: number) => api.admin.deleteProjectMember(projectId!, userId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["project-members", projectId] }),
  });

  if (projectId == null) {
    return (
      <SettingsCard title="按项目配置成员">
        <div className="py-4 text-body-sm text-mute">请选择一个项目后配置成员授权。</div>
      </SettingsCard>
    );
  }

  return (
    <SettingsCard title="按项目配置成员">
      <div className="py-4 space-y-4">
        <div className="grid grid-cols-1 md:grid-cols-[1fr_180px_auto] gap-2">
          <select
            value={selectedUserId}
            onChange={(e) => setSelectedUserId(e.target.value ? Number(e.target.value) : "")}
            className="px-3 py-2 text-body-sm bg-surface-card border border-hairline rounded-md"
          >
            <option value="">选择用户</option>
            {(usersData?.items ?? []).map((user) => (
              <option key={user.id} value={user.id}>
              {user.username}（{SYSTEM_ROLE_LABELS[user.role] ?? user.role}）
              </option>
            ))}
          </select>
          <select
            value={projectRole}
            onChange={(e) => setProjectRole(e.target.value as "manager" | "viewer")}
            className="px-3 py-2 text-body-sm bg-surface-card border border-hairline rounded-md"
          >
            <option value="viewer">只读</option>
            <option value="manager">管理员</option>
          </select>
          <button
            onClick={() => upsertMutation.mutate()}
            disabled={upsertMutation.isPending || selectedUserId === ""}
            className="inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-md bg-primary text-white text-btn-sm font-bold disabled:opacity-50"
          >
            {upsertMutation.isPending ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Check className="w-3.5 h-3.5" />}
            授权
          </button>
        </div>

        {isLoading && <div className="py-4 text-body-sm text-mute">加载项目成员中…</div>}
        {isError && <div className="py-4 text-body-sm text-danger">无法加载项目成员</div>}
        {data && (
          <div className="rounded-md border border-hairline overflow-hidden">
            {data.items.map((member) => (
              <div key={member.id} className="flex items-center justify-between gap-3 px-3 py-2 border-b border-hairline last:border-0">
                <div>
                  <div className="text-body-sm font-medium text-ink">{member.username}</div>
                  <div className="text-caption-sm text-mute">
                    {member.display_name || "-"} · {PROJECT_ROLE_LABELS[member.project_role] ?? member.project_role}
                  </div>
                </div>
                <button
                  onClick={() => deleteMutation.mutate(member.user_id)}
                  className="px-2.5 py-1 rounded-md border border-hairline text-mute hover:text-danger hover:bg-secondary-bg"
                >
                  移除
                </button>
              </div>
            ))}
            {data.items.length === 0 && (
              <div className="px-3 py-6 text-center text-body-sm text-mute">当前项目尚未授权给任何数据库用户。</div>
            )}
          </div>
        )}
      </div>
    </SettingsCard>
  );
}

