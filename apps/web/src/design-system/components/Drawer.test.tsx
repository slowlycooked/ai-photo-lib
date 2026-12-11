import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Drawer } from "./Drawer";

describe("Drawer", () => {
  it("open=false 不渲染任何内容", () => {
    render(
      <Drawer open={false} onClose={vi.fn()} title="目录">
        内容
      </Drawer>,
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("打开后渲染标题、内容与关闭按钮，Esc 触发 onClose", () => {
    const onClose = vi.fn();
    render(
      <Drawer open onClose={onClose} title="目录">
        <p>内容</p>
      </Drawer>,
    );
    expect(screen.getByRole("dialog", { name: "目录" })).toBeInTheDocument();
    expect(screen.getByText("内容")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("点击关闭按钮触发 onClose", () => {
    const onClose = vi.fn();
    render(
      <Drawer open onClose={onClose} title="目录">
        内容
      </Drawer>,
    );
    fireEvent.click(screen.getByRole("button", { name: "关闭目录" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
