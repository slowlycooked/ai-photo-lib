import { useState } from "react";
import { ChevronDownIcon, ChevronRightIcon, FolderIcon, PanelLeftClose, PanelLeftOpen, XIcon } from "lucide-react";
import { useFolderTree } from "@/hooks/useFolders";
import { FolderNode, FolderScope } from "@/api";
import { cn } from "@/lib/utils";

interface FolderTreeSidebarProps {
  projectId?: number | null;
  selectedFolderId?: number | null;
  folderScope?: FolderScope;
  onSelectFolder?: (folderId: number, scope: FolderScope) => void;
  onClearFolder?: () => void;
  isCollapsed?: boolean;
  onToggleCollapsed?: (collapsed: boolean) => void;
  /** Mobile drawer: replaces the collapse toggle with a close button. */
  onClose?: () => void;
}

interface FolderNodeState {
  [folderId: number]: boolean; // expanded state
}

export function FolderTreeSidebar({
  projectId,
  selectedFolderId,
  folderScope = "subtree",
  onSelectFolder,
  onClearFolder,
  isCollapsed = false,
  onToggleCollapsed,
  onClose,
}: FolderTreeSidebarProps) {
  const { data, isLoading } = useFolderTree(projectId);
  const [expandedFolders, setExpandedFolders] = useState<FolderNodeState>({});

  const toggleExpanded = (folderId: number) => {
    setExpandedFolders((prev) => ({
      ...prev,
      [folderId]: !prev[folderId],
    }));
  };

  const handleSelectFolder = (folderId: number) => {
    onSelectFolder?.(folderId, folderScope);
    onClose?.();
  };

  const renderFolderNode = (node: FolderNode, depth: number = 0) => {
    if (!node) return null;
    const isExpanded = node.id && expandedFolders[node.id];
    const isSelected = node.id === selectedFolderId;
    const hasChildren = node.children && node.children.length > 0;

    return (
      <div key={node.id}>
        <div
          className={cn(
            "flex items-center h-[30px] px-2 text-body-sm cursor-pointer rounded-sm",
            isSelected ? "bg-secondary-bg text-ink font-medium" : "text-mute hover:text-ink hover:bg-surface-card",
          )}
          style={{ paddingLeft: `${depth * 14 + 4}px` }}
        >
          {hasChildren ? (
            <button
              onClick={() => toggleExpanded(node.id)}
              className="mr-1 p-0 w-4 h-5 flex items-center justify-center hover:text-ink rounded-sm text-ash"
              aria-label={isExpanded ? "折叠文件夹" : "展开文件夹"}
            >
              {isExpanded ? <ChevronDownIcon size={14} /> : <ChevronRightIcon size={14} />}
            </button>
          ) : (
            <div className="w-4" />
          )}

          <button
            onClick={() => handleSelectFolder(node.id)}
            className="flex-1 text-left truncate"
            title={node.name || "全部照片"}
          >
            {node.name || "全部照片"}
          </button>

          <span
            className="text-caption-md text-ash ml-2 whitespace-nowrap tabular-nums"
            title="目录内照片数（含子目录，含不可浏览项）"
          >
            {node.photo_count_recursive}
          </span>
        </div>

        {isExpanded && hasChildren && (
          <div>
            {node.children!.map((child) => renderFolderNode(child, depth + 1))}
          </div>
        )}
      </div>
    );
  };

  if (isCollapsed) {
    return (
      <button
        onClick={() => onToggleCollapsed?.(false)}
        className="px-1.5 py-2 text-mute hover:text-ink hover:bg-surface-card rounded-sm"
        aria-label="展开文件夹树"
        title="展开文件夹树"
      >
        <PanelLeftOpen className="w-4 h-4" strokeWidth={1.5} />
      </button>
    );
  }

  return (
    <div className="flex flex-col h-full">
      <div className="flex items-center justify-between px-1 py-1.5">
        <h3 className="text-caption-md text-ash">目录</h3>
        <div className="flex items-center gap-0.5">
          {onClose ? (
            <button
              onClick={onClose}
              autoFocus
              className="p-1.5 text-ash hover:text-ink hover:bg-surface-card rounded-sm"
              aria-label="关闭目录"
              title="关闭目录"
            >
              <XIcon className="w-4 h-4" strokeWidth={1.5} />
            </button>
          ) : (
            <button
              onClick={() => onToggleCollapsed?.(true)}
              className="p-1.5 text-ash hover:text-ink hover:bg-surface-card rounded-sm"
              aria-label="折叠文件夹树"
              title="折叠文件夹树"
            >
              <PanelLeftClose className="w-4 h-4" strokeWidth={1.5} />
            </button>
          )}
          {selectedFolderId != null && (
            <button
              onClick={() => onClearFolder?.()}
              className="p-1.5 text-ash hover:text-ink hover:bg-surface-card rounded-sm"
              aria-label="清除文件夹筛选"
              title="清除文件夹筛选"
            >
              <XIcon className="w-4 h-4" strokeWidth={1.5} />
            </button>
          )}
        </div>
      </div>

      <div className="flex-1 overflow-y-auto">
        {isLoading ? (
          <div className="px-2 py-1.5 text-body-sm text-ash flex items-center gap-1.5">
            <FolderIcon className="w-3.5 h-3.5" strokeWidth={1.5} />
            加载中…
          </div>
        ) : data?.root ? (
          <div>{renderFolderNode(data.root)}</div>
        ) : (
          <div className="px-2 py-1.5 text-body-sm text-ash">无文件夹数据</div>
        )}
      </div>
    </div>
  );
}
