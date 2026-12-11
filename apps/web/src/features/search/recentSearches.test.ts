import { describe, expect, it, beforeEach } from "vitest";
import {
  addRecentSearch,
  clearRecentSearches,
  loadRecentSearches,
  removeRecentSearch,
} from "./recentSearches";

describe("recentSearches", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("新增去重并置顶，空查询忽略", () => {
    expect(addRecentSearch("  海边  ")).toEqual(["海边"]);
    expect(addRecentSearch("海边")).toEqual(["海边"]);
    expect(addRecentSearch("苗苗")).toEqual(["苗苗", "海边"]);
    expect(addRecentSearch("   ")).toEqual(["苗苗", "海边"]);
    expect(loadRecentSearches()).toEqual(["苗苗", "海边"]);
  });

  it("最多保留 10 条", () => {
    let items: string[] = [];
    for (let i = 1; i <= 12; i += 1) {
      items = addRecentSearch(`query-${i}`, items);
    }
    expect(items).toHaveLength(10);
    expect(items[0]).toBe("query-12");
    expect(items[9]).toBe("query-3");
  });

  it("删除单条和清空", () => {
    addRecentSearch("海边");
    addRecentSearch("苗苗");
    expect(removeRecentSearch("海边")).toEqual(["苗苗"]);
    expect(clearRecentSearches()).toEqual([]);
    expect(loadRecentSearches()).toEqual([]);
  });
});
