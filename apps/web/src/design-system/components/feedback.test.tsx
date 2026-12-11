import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ImageOff } from "lucide-react";
import { EmptyState } from "./EmptyState";
import { Skeleton } from "./Skeleton";
import { StatStrip } from "./StatStrip";
import { StatusBadge } from "./StatusBadge";
import { IconButton } from "./IconButton";
import { PageHeader } from "./PageHeader";

describe("StatusBadge / StatStrip", () => {
  it("状态徽章按语气着色", () => {
    render(<StatusBadge tone="success" label="已命名" />);
    expect(screen.getByText("已命名").className).toContain("text-success");
  });

  it("StatStrip 渲染数字并格式化", () => {
    render(
      <StatStrip
        ariaLabel="统计"
        items={[
          { label: "可浏览", value: 32763 },
          { label: "已加载", value: 47 },
        ]}
      />,
    );
    const strip = screen.getByRole("group", { name: "统计" });
    expect(strip).toHaveTextContent("32,763");
    expect(strip).toHaveTextContent("已加载");
  });
});

describe("EmptyState / Skeleton / IconButton / PageHeader", () => {
  it("EmptyState 支持图标、描述与操作", () => {
    const action = vi.fn();
    render(
      <EmptyState
        icon={ImageOff}
        title="还没有照片"
        description="先启动扫描导入照片"
        action={
          <button onClick={action} type="button">
            启动扫描
          </button>
        }
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("还没有照片");
    expect(screen.getByText("先启动扫描导入照片")).toBeInTheDocument();
  });

  it("Skeleton 保持 aria-hidden", () => {
    render(<Skeleton className="h-4 w-4" />);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("IconButton 需要 aria-label", () => {
    render(
      <IconButton label="折叠目录" onClick={vi.fn()}>
        <span>x</span>
      </IconButton>,
    );
    expect(screen.getByRole("button", { name: "折叠目录" })).toBeInTheDocument();
  });

  it("PageHeader 渲染标题与操作", () => {
    render(<PageHeader title="系统设置" actions={<button type="button">保存</button>} />);
    expect(screen.getByRole("heading", { name: "系统设置" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "保存" })).toBeInTheDocument();
  });
});
