import type { ReactNode, RefObject } from "react";

interface PageShellProps {
  children: ReactNode;
  className?: string;
  /** 传给外层滚动容器的 ref，供虚拟滚动等工作区使用 */
  scrollRef?: RefObject<HTMLDivElement>;
}

/**
 * 统一页面滚动容器。AppShell 的 main 是 overflow-hidden，
 * 页面根节点必须用 PageShell 才能滚动；工作区类页面可持有 scrollRef。
 */
export function PageShell({ children, className, scrollRef }: PageShellProps) {
  return (
    <div ref={scrollRef} className={["h-full overflow-y-auto", className].filter(Boolean).join(" ")}>
      {children}
    </div>
  );
}
