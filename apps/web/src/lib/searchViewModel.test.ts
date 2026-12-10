import { describe, expect, it } from "vitest";
import type {
  SearchResponse,
  SearchResultItem,
  SearchV3Interpretation,
} from "@/api/types";
import {
  buildPhotoEvidence,
  buildResultGroups,
  buildSearchExplanation,
  conditionState,
  describeEmptyResult,
  describeSearchStatus,
  parseConditionExpression,
  unboundMessage,
} from "./searchViewModel";

function item(photoId: number, group?: "matched" | "partial_match"): SearchResultItem {
  return { photo_id: photoId, matched_tags: [], score: 1, match_group: group } as unknown as SearchResultItem;
}

function v3Page(overrides: Partial<SearchResponse> = {}): SearchResponse {
  return {
    query: "q",
    total: 3,
    page: 1,
    page_size: 50,
    items: [],
    search_version: "v3",
    search_status: "complete",
    matched_count: 2,
    partial_match_count: 1,
    counts_exact: true,
    partial_count_exact: false,
    ...overrides,
  };
}

describe("结果分组", () => {
  it("a V2 response is one plain list", () => {
    const v2: SearchResponse = { query: "q", total: 2, page: 1, page_size: 50, items: [] };
    expect(buildResultGroups(v2, [item(1), item(2)])).toEqual([]);
    expect(buildResultGroups(undefined, [item(1)])).toEqual([]);
  });

  it("full matches come first and each group holds only its own photos", () => {
    const groups = buildResultGroups(v3Page(), [
      item(1, "matched"),
      item(2, "matched"),
      item(3, "partial_match"),
    ]);

    expect(groups.map((group) => [group.key, group.title, group.items.map((it) => it.photo_id)])).toEqual([
      ["matched", "完整匹配", [1, 2]],
      ["partial_match", "可能相关", [3]],
    ]);
    expect(groups[1].hint).toBe("部分条件无法确认");
    expect(groups[0].count).toBe(2);
    expect(groups[0].countExact).toBe(true);
    expect(groups[1].countExact).toBe(false);
  });

  it("without a full match the possible matches stand alone", () => {
    const groups = buildResultGroups(v3Page({ matched_count: 0 }), [item(9, "partial_match")]);

    expect(groups).toHaveLength(1);
    expect(groups[0].key).toBe("partial_match");
    expect(groups[0].hint).toBeUndefined();
  });

  it("a degraded search hides the full-match conclusion", () => {
    const groups = buildResultGroups(
      v3Page({ search_status: "degraded" }),
      [item(1, "matched"), item(2, "partial_match")],
    );

    expect(groups).toHaveLength(1);
    expect(groups[0].key).toBe("candidates");
    expect(groups[0].title).toBe("候选照片");
    expect(groups[0].items.map((it) => it.photo_id)).toEqual([1, 2]);
  });
});

describe("状态与数量", () => {
  it("V2 reports the total and the loading progress", () => {
    const v2: SearchResponse = { query: "q", total: 120, page: 1, page_size: 50, items: [] };
    expect(describeSearchStatus(v2, 50)).toEqual({
      tone: "neutral",
      message: "共找到 120 张照片",
      detail: "已加载 50 张",
    });
    expect(describeSearchStatus(v2, 120).detail).toBeUndefined();
  });

  it("V3 reports both groups and says when counts are not precise", () => {
    const exact = describeSearchStatus(v3Page(), 3);
    expect(exact).toEqual({
      tone: "neutral",
      message: "完整匹配 2 张，可能相关 1 张",
      detail: "已加载 3 张",
    });

    const inexact = describeSearchStatus(v3Page({ counts_exact: false }), 3);
    expect(inexact.detail).toBe("结果来自已检索的范围，不是全库精确计数；已加载 3 张");
  });

  it("says so when nothing satisfies every condition", () => {
    const status = describeSearchStatus(v3Page({ matched_count: 0 }), 1);
    expect(status.tone).toBe("notice");
    expect(status.message).toBe("本次搜索未找到满足全部条件的照片，可能相关 1 张");
  });

  it("an empty search tells a limited range apart from a real zero", () => {
    const limited = v3Page({ matched_count: 0, partial_match_count: 0, counts_exact: false });
    const complete = v3Page({ matched_count: 0, partial_match_count: 0 });
    expect(describeSearchStatus(limited, 0).message).toBe("已检索范围内暂无结果");
    expect(describeSearchStatus(complete, 0).message).toBe("本次搜索没有找到匹配的照片");
    expect(describeEmptyResult(limited)).toBe("已检索范围内暂无结果");
    expect(describeEmptyResult(complete)).toBe("本次搜索没有找到匹配的照片");
  });

  it("a degraded search announces that some conditions cannot be checked", () => {
    const status = describeSearchStatus(v3Page({ search_status: "degraded" }), 5);
    expect(status.message).toBe("当前为简化搜索，部分条件无法验证");
    expect(status.tone).toBe("notice");
  });
});

const INTERPRETATION: SearchV3Interpretation = {
  conditions: [
    { id: "c1", kind: "metadata", text: "2019 年", grounding_status: "resolved", requirement: "required" },
    {
      id: "c2",
      kind: "entity",
      text: "我",
      grounding_status: "unknown",
      requirement: "required",
      code: "self_person_not_configured",
    },
    {
      id: "c3",
      kind: "relation",
      text: "共同参与放风筝",
      grounding_status: "unresolved",
      requirement: "required",
    },
    { id: "c4", kind: "semantic", text: "有人", grounding_status: "resolved", requirement: "excluded" },
    { id: "c5", kind: "semantic", text: "晚上", grounding_status: "resolved", requirement: "preference" },
  ],
  logic: "",
  required_condition_ids: ["c1", "c2", "c3", "c4"],
  preference_ids: ["c5"],
  unbound: [
    { condition_id: "c2", entity_type: "person", reference: "我", code: "self_person_not_configured" },
  ],
};

describe("条件解释", () => {
  it("is absent for a response without an interpretation", () => {
    expect(buildSearchExplanation(undefined)).toBeNull();
    expect(buildSearchExplanation(null)).toBeNull();
  });

  it("keeps 同时满足, 排除 and preferences apart, with the server's state", () => {
    const explanation = buildSearchExplanation(INTERPRETATION)!;

    expect(explanation.tree).toEqual({
      type: "all",
      children: [
        { type: "condition", id: "c1" },
        { type: "condition", id: "c2" },
        { type: "condition", id: "c3" },
        { type: "exclude", child: { type: "condition", id: "c4" } },
      ],
    });
    expect(explanation.preferences.map((condition) => condition.text)).toEqual(["晚上"]);
    expect(explanation.byId.c1).toMatchObject({ kindLabel: "参数", state: "confirmed" });
    expect(explanation.byId.c2.state).toBe("unknown");
    // A relation without binding evidence stays unconfirmed, never "matched".
    expect(explanation.byId.c3).toMatchObject({ kindLabel: "关系", state: "pending" });
    expect(explanation.unbound).toEqual([
      {
        conditionId: "c2",
        entityType: "person",
        reference: "我",
        code: "self_person_not_configured",
        message: "还没有把「我」对应到人物身份。",
        needsIdentityBinding: true,
      },
    ]);
  });

  it("reads OR and nesting from the engine's expression text", () => {
    // "上海或杭州的夜景，最好在周末": (上海 OR 杭州) AND 夜景, the weekend apart.
    const interpretation: SearchV3Interpretation = {
      conditions: [
        { id: "c1", kind: "entity", text: "上海", grounding_status: "resolved", requirement: "required" },
        { id: "c2", kind: "entity", text: "杭州", grounding_status: "resolved", requirement: "required" },
        { id: "c3", kind: "semantic", text: "夜景", grounding_status: "resolved", requirement: "required" },
        { id: "c4", kind: "metadata", text: "周末", grounding_status: "resolved", requirement: "preference" },
      ],
      logic: "((c1 OR c2) AND c3)",
      required_condition_ids: ["c1", "c2", "c3"],
      preference_ids: ["c4"],
      unbound: [],
    };

    const explanation = buildSearchExplanation(interpretation)!;
    expect(explanation.tree).toEqual({
      type: "all",
      children: [
        { type: "any", children: [{ type: "condition", id: "c1" }, { type: "condition", id: "c2" }] },
        { type: "condition", id: "c3" },
      ],
    });
    expect(explanation.preferences.map((condition) => condition.text)).toEqual(["周末"]);
  });

  it("flattens a group nested in a group of the same kind", () => {
    const interpretation: SearchV3Interpretation = {
      ...INTERPRETATION,
      logic: "(c1 AND (c1 AND c3))",
      required_condition_ids: ["c1", "c3"],
    };
    const explanation = buildSearchExplanation(interpretation)!;
    expect(explanation.tree).toEqual({
      type: "all",
      children: [{ type: "condition", id: "c1" }, { type: "condition", id: "c1" }, { type: "condition", id: "c3" }],
    });
  });

  it("prefers a structured expression and falls back when the text is not usable", () => {
    const structured = {
      ...INTERPRETATION,
      logic: "(c1 AND c3)",
      expression: { op: "or", children: [{ ref: "c1" }, { ref: "c3" }] },
    } as SearchV3Interpretation;
    expect(buildSearchExplanation(structured)!.tree).toEqual({
      type: "any",
      children: [{ type: "condition", id: "c1" }, { type: "condition", id: "c3" }],
    });

    // A condition id the response does not list, or free text, is not trusted.
    const unknownRef = { ...INTERPRETATION, logic: "(c1 AND c99)" } as SearchV3Interpretation;
    expect(buildSearchExplanation(unknownRef)!.tree).toEqual(buildSearchExplanation(INTERPRETATION)!.tree);
    const freeText = { ...INTERPRETATION, logic: "上海或杭州的夜景" } as SearchV3Interpretation;
    expect(buildSearchExplanation(freeText)!.tree).toEqual(buildSearchExplanation(INTERPRETATION)!.tree);
  });
});

describe("表达式解析", () => {
  it("parses the engine's compact rendering", () => {
    expect(parseConditionExpression("(c1 AND c2)")).toEqual({
      op: "and",
      children: [{ op: "ref", ref: "c1" }, { op: "ref", ref: "c2" }],
    });
    expect(parseConditionExpression("NOT (c1)")).toEqual({
      op: "not",
      child: { op: "ref", ref: "c1" },
    });
    expect(parseConditionExpression("(NOT (c1) OR NOT (c2))")).toEqual({
      op: "or",
      children: [
        { op: "not", child: { op: "ref", ref: "c1" } },
        { op: "not", child: { op: "ref", ref: "c2" } },
      ],
    });
    // The engine always parenthesises an and/or node, so a flat sequence is
    // not part of the grammar and is not guessed at.
    expect(parseConditionExpression("a AND b OR c")).toBeNull();
  });

  it("refuses anything that is not that grammar", () => {
    for (const text of ["", "(c1 AND", "c1 c2", "(c1) (c2)", "AND c1", "NOT c1"]) {
      expect(parseConditionExpression(text)).toBeNull();
    }
  });
});

describe("单张照片的匹配依据", () => {
  const explanation = buildSearchExplanation(INTERPRETATION);

  it("is absent without condition-level data", () => {
    expect(buildPhotoEvidence(item(1, "matched"), explanation)).toBeNull();
  });

  it("lists what was checked, the verdict and the source, unconfirmed last", () => {
    const photo = {
      ...item(7, "partial_match"),
      conditions: { matched: ["c1"], unknown: ["c3"], conflict: [] },
      matched_conditions: [{ id: "c1", text: "2019 年", kind: "metadata" }],
      evidence: {
        c1: {
          status: "matched",
          score: 1,
          sources: [{ type: "exif", value: "2019-08-17" }],
          reason: "taken_at inside the range",
        },
        c3: { status: "unknown", score: 0, sources: [], reason: "relation needs a V3 analysis" },
      },
    } as unknown as SearchResultItem;

    const rows = buildPhotoEvidence(photo, explanation)!;
    expect(rows).toEqual([
      {
        id: "c1",
        text: "2019 年",
        kindLabel: "参数",
        verdict: "matched",
        sources: [{ label: "EXIF", value: "2019-08-17" }],
      },
      {
        id: "c3",
        text: "共同参与放风筝",
        kindLabel: "关系",
        verdict: "pending",
        sources: [],
      },
    ]);
  });
});

describe("文案", () => {
  it("maps the server's grounding status to a state", () => {
    expect(conditionState("resolved")).toBe("confirmed");
    expect(conditionState("not_applicable")).toBe("confirmed");
    for (const status of ["ambiguous", "unverified", "unresolved"]) {
      expect(conditionState(status)).toBe("pending");
    }
    expect(conditionState("unknown")).toBe("unknown");
    expect(conditionState(undefined)).toBe("unknown");
  });

  it("explains an unbound condition by its code", () => {
    expect(unboundMessage("ambiguous_person_name", "苗苗", "person")).toBe(
      "「苗苗」对应多个人物，无法确定是哪一位。",
    );
    expect(unboundMessage("no_library_location_evidence", "海边", "place")).toBe(
      "图库里还没有标记为「海边」的地点。",
    );
    expect(unboundMessage("something_new", "X", "thing")).toBe("「X」未能对应到图库里的数据。");
  });
});
