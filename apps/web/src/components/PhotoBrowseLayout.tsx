import { ReactNode, useEffect, useState } from "react";
import { FolderIcon } from "lucide-react";
import { FolderTreeSidebar } from "./FolderTreeSidebar";
import { FolderScope } from "@/api";

interface PhotoBrowseLayoutProps {
  projectId?: number | null;
  selectedFolderId?: number | null;
  folderScope?: FolderScope;
  onSelectFolder?: (folderId: number, scope: FolderScope) => void;
  onClearFolder?: () => void;
  children?: ReactNode;
}

export function PhotoBrowseLayout({
  projectId,
  selectedFolderId,
  folderScope = "subtree",
  onSelectFolder,
  onClearFolder,
  children,
}: PhotoBrowseLayoutProps) {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);

  useEffect(() => {
    if (!drawerOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setDrawerOpen(false);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [drawerOpen]);

  const handleSelectFolder = (folderId: number, scope: FolderScope) => {
    onSelectFolder?.(folderId, scope);
    setDrawerOpen(false);
  };

  return (
    <div className="flex w-full items-start gap-6">
      {/* 左侧：桌面常驻文件夹树；窄屏改为抽屉，避免挤压缩略图 */}
      <div
        className={`hidden 2xl:block transition-all duration-200 ${
          sidebarCollapsed ? "w-12" : "w-52"
        } sticky top-0 max-h-[calc(100vh-11rem)] self-start flex-shrink-0 overflow-y-auto`}
      >
        <FolderTreeSidebar
          projectId={projectId}
          selectedFolderId={selectedFolderId}
          folderScope={folderScope}
          onSelectFolder={onSelectFolder}
          onClearFolder={onClearFolder}
          isCollapsed={sidebarCollapsed}
          onToggleCollapsed={setSidebarCollapsed}
        />
      </div>

      {/* 右侧：照片和时间线 */}
      <div className="min-w-0 flex-1 overflow-clip">
        <div className="mb-3 flex items-center gap-2 2xl:hidden">
          <button
            type="button"
            onClick={() => setDrawerOpen(true)}
            className="inline-flex h-9 items-center gap-2 rounded-sm border border-hairline bg-canvas px-3 text-btn-sm font-medium text-ink hover:bg-surface-card focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
            aria-haspopup="dialog"
            aria-expanded={drawerOpen}
          >
            <FolderIcon className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
            目录
          </button>
          {selectedFolderId != null && (
            <button
              type="button"
              onClick={() => onClearFolder?.()}
              className="text-caption-sm text-mute hover:text-ink"
            >
              清除目录筛选
            </button>
          )}
        </div>
        {children}
      </div>

      {drawerOpen && (
        <>
          <div
            className="fixed inset-0 z-40 bg-black/20 2xl:hidden"
            onClick={() => setDrawerOpen(false)}
            aria-hidden="true"
          />
          <aside
            className="fixed inset-y-0 left-0 z-50 w-[min(80vw,300px)] overflow-y-auto bg-surface-soft p-3 shadow-lg 2xl:hidden"
            role="dialog"
            aria-modal="true"
            aria-label="目录"
          >
            <FolderTreeSidebar
              projectId={projectId}
              selectedFolderId={selectedFolderId}
              folderScope={folderScope}
              onSelectFolder={handleSelectFolder}
              onClearFolder={onClearFolder}
              onClose={() => setDrawerOpen(false)}
            />
          </aside>
        </>
      )}
    </div>
  );
}
