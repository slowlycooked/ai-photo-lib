import { beforeEach, describe, expect, it } from "vitest";
import {
  deleteSavedSearch,
  listSavedSearches,
  saveCurrentSearch,
} from "./savedSearches";

describe("savedSearches", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("scopes saved searches per project and dedupes identical queries", () => {
    saveCurrentSearch(1, "夜景", "q=%E5%A4%9C%E6%99%AF");
    saveCurrentSearch(1, "夜景", "q=%E5%A4%9C%E6%99%AF");
    saveCurrentSearch(2, "海边", "q=%E6%B5%B7%E8%BE%B9");

    const project1 = listSavedSearches(1);
    expect(project1).toHaveLength(1);
    expect(project1[0]?.name).toBe("夜景");
    expect(listSavedSearches(2)).toHaveLength(1);
    expect(listSavedSearches(null)).toHaveLength(0);
  });

  it("keeps the newest entries first and deletes by id", () => {
    saveCurrentSearch(1, "夜景", "q=night");
    saveCurrentSearch(1, "海边", "q=beach");

    let saved = listSavedSearches(1);
    expect(saved[0]?.name).toBe("海边");
    expect(saved).toHaveLength(2);

    saved = deleteSavedSearch(saved[0]!.id);
    expect(saved).toHaveLength(1);
    expect(saved[0]?.name).toBe("夜景");
  });
});
