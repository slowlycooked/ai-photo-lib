import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SegmentedControl } from "./SegmentedControl";

describe("SegmentedControl", () => {
  const options = [
    { value: "large", label: "大图" },
    { value: "compact", label: "紧凑" },
  ] as const;

  it("radiogroup 语义与选中态", () => {
    render(
      <SegmentedControl options={[...options]} value="large" onChange={vi.fn()} ariaLabel="浏览模式" />,
    );
    const group = screen.getByRole("radiogroup", { name: "浏览模式" });
    expect(group).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "大图" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "紧凑" })).toHaveAttribute("aria-checked", "false");
  });

  it("点击触发 onChange", () => {
    const onChange = vi.fn();
    render(
      <SegmentedControl options={[...options]} value="large" onChange={onChange} ariaLabel="浏览模式" />,
    );
    fireEvent.click(screen.getByRole("radio", { name: "紧凑" }));
    expect(onChange).toHaveBeenCalledWith("compact");
  });
});
