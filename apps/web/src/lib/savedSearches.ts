export interface SavedSearch {
  id: string;
  projectId: number | null;
  name: string;
  /** Full query string (`q=…&mode=…`), ready for `new URLSearchParams`. */
  search: string;
  createdAt: number;
}

const STORAGE_KEY = "ai-photo-lib:saved-searches:v1";
const MAX_ITEMS = 20;

function readAll(): SavedSearch[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as SavedSearch[];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function writeAll(items: SavedSearch[]): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
  } catch {
    // localStorage unavailable: saving is simply disabled for this session.
  }
}

export function listSavedSearches(projectId: number | null): SavedSearch[] {
  return readAll()
    .filter((item) => item.projectId === projectId)
    .sort((a, b) => b.createdAt - a.createdAt);
}

export function saveCurrentSearch(
  projectId: number | null,
  name: string,
  search: string,
): SavedSearch[] {
  const entry: SavedSearch = {
    id: `${Date.now()}-${Math.random().toString(16).slice(2, 8)}`,
    projectId,
    name,
    search,
    createdAt: Date.now(),
  };
  const rest = readAll().filter(
    (item) => !(item.projectId === projectId && item.search === search),
  );
  writeAll([entry, ...rest].slice(0, MAX_ITEMS));
  return listSavedSearches(projectId);
}

export function deleteSavedSearch(id: string): SavedSearch[] {
  writeAll(readAll().filter((item) => item.id !== id));
  return readAll();
}
