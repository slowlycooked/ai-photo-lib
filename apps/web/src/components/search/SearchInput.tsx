import { useLayoutEffect, useRef, type KeyboardEvent, type RefObject } from "react";
import { Search, X } from "lucide-react";

interface SearchInputProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onClear: () => void;
  /** Lets the page focus the box, e.g. for "修改查询". */
  inputRef?: RefObject<HTMLTextAreaElement>;
  placeholder?: string;
  autoFocus?: boolean;
  /** Accessible name of the submit button. */
  submitLabel?: string;
}

/** Taller than this the box scrolls instead of growing. */
const MAX_HEIGHT_PX = 168;

function isComposing(event: KeyboardEvent<HTMLTextAreaElement>): boolean {
  return event.nativeEvent.isComposing || event.keyCode === 229;
}

/**
 * Wide search box for whole sentences.
 *
 * Enter submits once; Shift+Enter adds a line break. The Enter that confirms
 * an IME candidate is not a submit: both the composition flag and the
 * `keydown` with keyCode 229 that some browsers send are ignored.
 */
export function SearchInput({
  value,
  onChange,
  onSubmit,
  onClear,
  inputRef,
  placeholder = "描述你想找的照片，可以用一句完整的话",
  autoFocus = false,
  submitLabel = "搜索",
}: SearchInputProps) {
  const innerRef = useRef<HTMLTextAreaElement>(null);
  const textareaRef = inputRef ?? innerRef;

  // Grow with the text so a long sentence stays fully readable.
  useLayoutEffect(() => {
    const node = textareaRef.current;
    if (!node) return;
    node.style.height = "0px";
    node.style.height = `${Math.min(node.scrollHeight, MAX_HEIGHT_PX)}px`;
  }, [value, textareaRef]);

  useLayoutEffect(() => {
    if (!autoFocus) return;
    const node = textareaRef.current;
    if (!node) return;
    node.focus();
    const end = node.value.length;
    node.setSelectionRange(end, end);
  }, [autoFocus, textareaRef]);

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== "Enter" || event.shiftKey) return;
    // Enter inside an IME composition confirms the candidate, not the search.
    if (isComposing(event)) return;
    event.preventDefault();
    onSubmit();
  }

  return (
    <form
      role="search"
      aria-label="照片搜索"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
      className="flex items-end gap-2 rounded-md border border-hairline bg-canvas px-3 py-2 transition-shadow focus-within:border-transparent focus-within:ring-2 focus-within:ring-focus-outer"
    >
      <Search
        className="mb-2.5 h-4 w-4 shrink-0 text-ash"
        strokeWidth={1.5}
        aria-hidden="true"
      />
      <textarea
        ref={textareaRef}
        rows={1}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={handleKeyDown}
        placeholder={placeholder}
        aria-label="搜索照片"
        className="min-h-[34px] flex-1 resize-none bg-transparent py-1.5 text-body-md leading-[1.5] text-ink placeholder:text-ash focus:outline-none"
      />
      {value ? (
        <button
          type="button"
          onClick={onClear}
          aria-label="清除搜索"
          className="mb-1 inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-sm text-ash transition-colors hover:bg-secondary-bg hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      ) : null}
      <button
        type="submit"
        className="mb-1 inline-flex h-8 shrink-0 cursor-pointer items-center rounded-sm bg-primary px-4 text-btn-sm font-semibold text-white transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
      >
        {submitLabel}
      </button>
    </form>
  );
}
