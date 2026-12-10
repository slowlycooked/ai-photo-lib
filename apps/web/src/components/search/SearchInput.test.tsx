import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { SearchInput } from "./SearchInput";

const LONG_SENTENCE =
  "2019 年夏天我和苗苗在海边放风筝，风筝是红色的小燕子，那天傍晚风很大，照片大概是在日落前半小时拍的";

function renderInput(overrides: Partial<Parameters<typeof SearchInput>[0]> = {}) {
  const props = {
    value: LONG_SENTENCE,
    onChange: vi.fn(),
    onSubmit: vi.fn(),
    onClear: vi.fn(),
    ...overrides,
  };
  render(<SearchInput {...props} />);
  return props;
}

describe("SearchInput", () => {
  it("submits a long sentence exactly once on Enter and keeps it whole", async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderInput();

    const box = screen.getByLabelText("搜索照片");
    expect(box).toHaveValue(LONG_SENTENCE);
    await user.type(box, "{Enter}");

    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(box).toHaveValue(LONG_SENTENCE);
  });

  it("does not search while an IME is confirming a candidate", () => {
    const { onSubmit } = renderInput();
    const box = screen.getByLabelText("搜索照片");

    fireEvent.compositionStart(box);
    // Chrome and Firefox flag the composition; Safari sends keyCode 229.
    fireEvent.keyDown(box, { key: "Enter", isComposing: true });
    fireEvent.keyDown(box, { key: "Enter", keyCode: 229 });
    fireEvent.compositionEnd(box);
    expect(onSubmit).not.toHaveBeenCalled();

    // The same key after the composition is a search.
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it("lets Shift+Enter add a line without searching", () => {
    const { onSubmit } = renderInput();
    fireEvent.keyDown(screen.getByLabelText("搜索照片"), { key: "Enter", shiftKey: true });
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("clears through a named button", async () => {
    const user = userEvent.setup();
    const { onClear } = renderInput();

    await user.click(screen.getByRole("button", { name: "清除搜索" }));
    expect(onClear).toHaveBeenCalledTimes(1);
  });

  it("does not show a clear button when the box is empty", () => {
    renderInput({ value: "" });
    expect(screen.queryByRole("button", { name: "清除搜索" })).not.toBeInTheDocument();
  });
});
