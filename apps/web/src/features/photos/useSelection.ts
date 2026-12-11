import { useCallback, useEffect, useRef, useState } from "react";

export function computeShiftSelection(
  orderedIds: number[],
  anchorIndex: number,
  currentIndex: number,
  select: boolean,
): { add: number[]; remove: number[] } {
  const lo = Math.max(0, Math.min(anchorIndex, currentIndex));
  const hi = Math.min(orderedIds.length - 1, Math.max(anchorIndex, currentIndex));
  const range: number[] = [];
  for (let i = lo; i <= hi; i += 1) {
    const id = orderedIds[i];
    if (id != null) range.push(id);
  }
  return select ? { add: range, remove: [] } : { add: [], remove: range };
}

interface UseSelectionOptions {
  orderedIds: number[];
  /** 变化时清空选择，例如项目、目录、日期、搜索条件 */
  resetKey: string;
}

export interface UseSelectionResult {
  selectedIds: Set<number>;
  count: number;
  isSelected: (photoId: number) => boolean;
  toggle: (photoId: number, checked: boolean, index: number, shiftKey: boolean) => void;
  setMany: (photoIds: number[], select: boolean) => void;
  clear: () => void;
}

export function useSelection({ orderedIds, resetKey }: UseSelectionOptions): UseSelectionResult {
  const [selectedIds, setSelectedIds] = useState<Set<number>>(() => new Set());
  const anchorIndexRef = useRef<number | null>(null);

  useEffect(() => {
    setSelectedIds(new Set());
    anchorIndexRef.current = null;
  }, [resetKey]);

  const toggle = useCallback(
    (photoId: number, checked: boolean, index: number, shiftKey: boolean) => {
      const anchor = anchorIndexRef.current;
      setSelectedIds((previous) => {
        const next = new Set(previous);
        if (shiftKey && anchor != null) {
          const { add, remove } = computeShiftSelection(orderedIds, anchor, index, checked);
          for (const id of add) next.add(id);
          for (const id of remove) next.delete(id);
        } else {
          if (checked) next.add(photoId);
          else next.delete(photoId);
          anchorIndexRef.current = index;
        }
        return next;
      });
    },
    [orderedIds],
  );

  const setMany = useCallback((photoIds: number[], select: boolean) => {
    setSelectedIds((previous) => {
      const next = new Set(previous);
      for (const id of photoIds) {
        if (select) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }, []);

  const clear = useCallback(() => setSelectedIds(new Set()), []);

  const isSelected = useCallback((photoId: number) => selectedIds.has(photoId), [selectedIds]);

  return { selectedIds, count: selectedIds.size, isSelected, toggle, setMany, clear };
}
