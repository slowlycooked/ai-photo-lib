import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ConnectionTest } from "./ConnectionTest";
import { DataTable, type DataColumn } from "./DataTable";
import { Dialog } from "./Dialog";
import { FormField } from "./FormField";
import { SaveBar } from "./SaveBar";

describe("FormField", () => {
  it("connects the control to its label, hint, and error", () => {
    render(
      <FormField id="endpoint" label="服务地址" hint="填写本地服务地址" error="地址不能为空" required>
        {({ id, "aria-describedby": describedBy, "aria-invalid": invalid }) => (
          <input id={id} aria-describedby={describedBy} aria-invalid={invalid} />
        )}
      </FormField>,
    );

    expect(screen.getByLabelText(/服务地址/)).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveAttribute("aria-describedby", "endpoint-hint endpoint-error");
    expect(screen.getByRole("textbox")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("alert")).toHaveTextContent("地址不能为空");
  });
});

describe("SaveBar", () => {
  it("disables save while pending and announces the outcome", async () => {
    const onSave = vi.fn(() => new Promise((resolve) => setTimeout(resolve, 20)));
    render(<SaveBar onSave={onSave} onDiscard={vi.fn()} successMessage="已保存" />);

    const saveButton = screen.getByRole("button", { name: "保存" });
    fireEvent.click(saveButton);
    expect(saveButton).toBeDisabled();
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("已保存"));
    expect(onSave).toHaveBeenCalledTimes(1);
  });

  it("shows an error without replacing the caller's confirmation semantics", async () => {
    const onSave = vi.fn(() => Promise.reject(new Error("保存失败")));
    render(<SaveBar onSave={onSave} />);

    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("保存失败"));
  });
});

describe("ConnectionTest", () => {
  it("runs once at a time and renders the final state", async () => {
    const resolvers: Array<() => void> = [];
    const onTest = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolvers.push(resolve);
        }),
    );
    render(<ConnectionTest onTest={onTest} successMessage="连接成功" />);

    fireEvent.click(screen.getByRole("button", { name: "测试连接" }));
    expect(screen.getByRole("button", { name: "测试连接" })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("正在测试连接");

    resolvers.pop()?.();
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("连接成功"));
  });
});

describe("DataTable", () => {
  type Row = { id: number; name: string; status: string };
  const columns: DataColumn<Row>[] = [
    { key: "name", header: "名称", render: (row) => row.name },
    { key: "status", header: "状态", align: "right" },
  ];

  it("renders accessible rows and an empty state", () => {
    const { rerender } = render(
      <DataTable caption="模型列表" columns={columns} rows={[{ id: 1, name: "VLM", status: "active" }]} rowKey={(row) => row.id} />,
    );

    expect(screen.getByRole("table", { name: "模型列表" })).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /VLM active/ })).toBeInTheDocument();

    rerender(
      <DataTable caption="模型列表" columns={columns} rows={[]} rowKey={(row) => row.id} emptyMessage="暂无模型" />,
    );
    expect(screen.getByText("暂无模型")).toBeInTheDocument();
  });

  it("marks the loading state without replacing the table", () => {
    render(
      <DataTable caption="模型列表" columns={columns} rows={[]} rowKey={(row) => row.id} loading />,
    );

    expect(screen.getByRole("table", { name: "模型列表" })).toHaveAttribute("aria-busy", "true");
  });
});

describe("Dialog", () => {
  it("labels the dialog, focuses close, and supports Escape", () => {
    const onClose = vi.fn();
    render(
      <Dialog
        open
        onClose={onClose}
        title="确认移除"
        description="原图将写入清单，不会被直接删除。"
      >
        <p>内容</p>
      </Dialog>,
    );

    const dialog = screen.getByRole("dialog", { name: "确认移除" });
    const describedById = dialog.getAttribute("aria-describedby");
    expect(describedById).toBeTruthy();
    expect(document.getElementById(describedById!)).toHaveTextContent(
      "原图将写入清单，不会被直接删除。",
    );
    expect(screen.getByRole("button", { name: "关闭确认移除" })).toHaveFocus();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("renders nothing when closed", () => {
    render(<Dialog open={false} onClose={vi.fn()} title="隐藏">内容</Dialog>);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
