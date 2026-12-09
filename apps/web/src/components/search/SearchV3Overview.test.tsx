import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { SearchDebugPayload, SearchResponse } from "@/api/types";

import { SearchDebugPanel } from "./SearchDebugPanel";
import { SearchV3Overview, unboundMessage } from "./SearchV3Overview";

function v3Response(overrides: Partial<SearchResponse> = {}): SearchResponse {
  return {
    query: "q",
    total: 0,
    page: 1,
    page_size: 50,
    items: [],
    search_version: "v3",
    search_status: "complete",
    matched_count: 0,
    partial_match_count: 0,
    counts_exact: true,
    ...overrides,
  };
}

describe("SearchV3Overview", () => {
  it("renders nothing for a V2 response", () => {
    const { container } = render(
      <SearchV3Overview response={{ query: "q", total: 0, page: 1, page_size: 50, items: [] }} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("explains degradation, binding problems and an inexact count", () => {
    render(
      <SearchV3Overview
        response={v3Response({
          search_status: "degraded",
          counts_exact: false,
          matched_count: 1,
          interpretation: {
            conditions: [
              { id: "me", kind: "entity", text: "self", grounding_status: "unresolved", requirement: "required", code: "self_person_not_configured" },
              { id: "night", kind: "semantic", text: "夜景", grounding_status: "not_applicable", requirement: "excluded" },
              { id: "sunset", kind: "semantic", text: "日落", grounding_status: "not_applicable", requirement: "preference" },
            ],
            logic: "me",
            required_condition_ids: ["me"],
            preference_ids: ["sunset"],
            unbound: [{ condition_id: "me", entity_type: "person", reference: "self", code: "self_person_not_configured" }],
          },
        })}
      />,
    );
    expect(screen.getByText("尚未配置“我”对应的人物身份。")).toBeInTheDocument();
    expect(screen.getByText(/查询未能完整理解/)).toBeInTheDocument();
    expect(screen.getByText(/不是全库精确计数/)).toBeInTheDocument();
    const chips = screen.getAllByTestId("v3-condition-chip");
    expect(chips.map((chip) => chip.getAttribute("data-requirement"))).toEqual(["required", "excluded", "preference"]);
    expect(chips[0].getAttribute("data-unbound")).toBe("true");
    expect(chips[1]).toHaveTextContent("不含");
    expect(chips[2]).toHaveTextContent("最好");
  });

  it("lists warnings on demand", () => {
    render(<SearchV3Overview response={v3Response({ matched_count: 2, warnings: ["candidate budget reached"] })} />);
    expect(screen.getByText("提示（1）")).toBeInTheDocument();
    expect(screen.getByText("candidate budget reached")).toBeInTheDocument();
  });

  it("maps every binding failure to a sentence", () => {
    expect(unboundMessage("no_named_person", "小明", "person")).toContain("小明");
    expect(unboundMessage("ambiguous_person_name", "小明", "person")).toContain("多个人物");
    expect(unboundMessage("no_library_location_evidence", "上海", "place")).toContain("上海");
    expect(unboundMessage("something_new", "上海", "place")).toContain("上海");
  });
});

describe("SearchDebugPanel with a V3 trace", () => {
  it("renders the compositional trace instead of the V2 fields", () => {
    const payload = {
      search_version: "v3",
      trace_id: "abc",
      search_status: "complete",
      planner: { model: "planner-test", invocation_count: 1, latency_ms: 5 },
      query_plan: { expression_text: "(a AND b)", conditions: [{ id: "a", kind: "semantic", concept: "海边" }] },
      grounding: [{ condition_id: "a", grounding_status: "not_applicable" }],
      execution_plan: { strict_scope: ["a"], not_pushed: { b: "condition is negated: not pushable as a positive filter" } },
      retrieval: { merged_candidates: 3, rescored_candidates: 3, truncated: false },
      evaluation: { matched: 1, partial_match: 2, excluded: 0 },
      latency_ms: { planner: 5, total: 9 },
      warnings: [],
      counts_exact: true,
    } as unknown as SearchDebugPayload;
    render(<SearchDebugPanel payload={payload} />);
    expect(screen.getByTestId("search-v3-debug")).toBeInTheDocument();
    expect(screen.getByText(/Search Debug · V3/)).toBeInTheDocument();
    expect(screen.getByText(/planner-test/)).toBeInTheDocument();
    expect(screen.queryByText(/query_plan.intent/)).not.toBeInTheDocument();
  });

  it("keeps the V2 panel for a V2 payload", () => {
    const payload = { query_plan: {}, original_query: "", normalized_query: "" } as unknown as SearchDebugPayload;
    render(<SearchDebugPanel payload={payload} />);
    expect(screen.queryByTestId("search-v3-debug")).not.toBeInTheDocument();
    expect(screen.getByText(/Search Debug/)).toBeInTheDocument();
  });
});
