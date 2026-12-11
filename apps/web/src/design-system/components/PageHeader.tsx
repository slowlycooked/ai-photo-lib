import type { ReactNode } from "react";

interface PageHeaderProps {
  title: string;
  description?: string;
  /** 右侧操作区（按钮、开关等） */
  actions?: ReactNode;
}

export function PageHeader({ title, description, actions }: PageHeaderProps) {
  return (
    <header className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-heading-lg font-semibold text-ink">{title}</h1>
        {description && <p className="mt-1 text-body-sm text-mute">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}
