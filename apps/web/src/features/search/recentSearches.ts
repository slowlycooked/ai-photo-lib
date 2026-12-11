const STORAGE_KEY = "ai-photo-lib:recent-searches";
const MAX_ITEMS = 10;

export function loadRecentSearches(): string[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is string => typeof item === "string")
      .map((item) => item.trim())
      .filter(Boolean)
      .slice(0, MAX_ITEMS);
  } catch {
    return [];
  }
}

function persist(items: string[]) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
  } catch {
    // localStorage 不可用时仅本次会话生效
  }
}

export function addRecentSearch(query: string, current = loadRecentSearches()): string[] {
  const normalized = query.trim();
  if (!normalized) return current;
  const next = [normalized, ...current.filter((item) => item !== normalized)].slice(0, MAX_ITEMS);
  persist(next);
  return next;
}

export function removeRecentSearch(query: string, current = loadRecentSearches()): string[] {
  const next = current.filter((item) => item !== query);
  persist(next);
  return next;
}

export function clearRecentSearches(): string[] {
  persist([]);
  return [];
}
