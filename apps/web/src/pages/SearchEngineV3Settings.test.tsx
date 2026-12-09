import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { SearchEngineV3Settings } from "./SearchEngineV3Settings";

describe("SearchEngineV3Settings", () => {
  it("defaults to the V2 engine and keeps the other quality settings", () => {
    const onChange = vi.fn();
    render(<SearchEngineV3Settings quality={{ vector_strict_score: 0.5 }} onChange={onChange} />);

    const select = screen.getByLabelText(/search_engine_version/) as HTMLSelectElement;
    expect(select.value).toBe("v2");
    expect(screen.queryByText("高级参数")).not.toBeInTheDocument();

    fireEvent.change(select, { target: { value: "v3" } });

    expect(onChange).toHaveBeenCalledWith({ vector_strict_score: 0.5, search_engine_version: "v3" });
  });

  it("shows the advanced parameters for V3 and stores them under search_v3", () => {
    const onChange = vi.fn();
    const quality = { search_engine_version: "v3", search_v3: { candidate_budget: 2000, reranker_mode: "none" } };
    render(<SearchEngineV3Settings quality={quality} onChange={onChange} />);

    expect(screen.getByText("高级参数")).toBeInTheDocument();
    const budget = screen.getByLabelText(/candidate_budget/) as HTMLInputElement;
    expect(budget.value).toBe("2000");

    fireEvent.change(budget, { target: { value: "3000" } });
    expect(onChange).toHaveBeenLastCalledWith({
      search_engine_version: "v3",
      search_v3: { candidate_budget: 3000, reranker_mode: "none" },
    });

    const reranker = screen.getByLabelText(/reranker_mode/) as HTMLSelectElement;
    fireEvent.change(reranker, { target: { value: "llm_text_verifier" } });
    expect(onChange).toHaveBeenLastCalledWith({
      search_engine_version: "v3",
      search_v3: { candidate_budget: 2000, reranker_mode: "llm_text_verifier" },
    });
  });

  it("ignores text that is not a number instead of storing NaN", () => {
    const onChange = vi.fn();
    render(<SearchEngineV3Settings quality={{ search_engine_version: "v3" }} onChange={onChange} />);
    const budget = screen.getByLabelText(/candidate_budget/) as HTMLInputElement;
    fireEvent.change(budget, { target: { value: "abc" } });
    expect(onChange).not.toHaveBeenCalled();
  });
});
