import type { SearchResultItem } from "@/api/types";
import { MasonryGrid } from "@/components/MasonryGrid";
import { SearchCard } from "@/components/search/SearchCard";

interface SearchResultMasonryProps {
  items: SearchResultItem[];
  debug?: boolean;
  onPreview?: (item: SearchResultItem) => void;
  /** In a flat list (V2 or a degraded search) show the state of each photo. */
  showMatchState?: boolean;
}

export function SearchResultMasonry({ items, debug, onPreview, showMatchState = false }: SearchResultMasonryProps) {
  return (
    <MasonryGrid
      items={items}
      getKey={(item) => item.photo_id}
      getItemHeight={(item) => (item.width && item.height ? item.height / item.width + 0.6 : 1.35)}
      renderItem={(item) => (
        <SearchCard
          item={item}
          debug={debug}
          onPreview={onPreview}
          showMatchState={showMatchState}
        />
      )}
    />
  );
}
