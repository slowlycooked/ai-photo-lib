import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { ThemeProvider, useTheme } from "./ThemeContext";

function Probe() {
  const { theme, toggleTheme } = useTheme();
  return <button onClick={toggleTheme}>{theme}</button>;
}

describe("ThemeContext", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.dataset.theme = "";
  });

  it("defaults to dark and persists a toggle to light", () => {
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );

    const toggle = screen.getByRole("button");
    expect(toggle).toHaveTextContent("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");

    fireEvent.click(toggle);

    expect(toggle).toHaveTextContent("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem("ai-photo-lib:theme")).toBe("light");
  });
});
