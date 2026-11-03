import { ReactNode, useState } from "react";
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

  return (
    <div className="flex w-full items-start gap-6">
      {/* 左侧：文件夹树（常驻展开，与时间线导轨分列两侧） */}
      <div
        className={`transition-all duration-200 ${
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
        {children}
      </div>
    </div>
  );
}
