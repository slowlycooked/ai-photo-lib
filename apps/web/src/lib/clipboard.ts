/**
 * Copy text to the clipboard. Resolves to whether the copy worked, so callers
 * can tell the user instead of failing silently.
 */
export async function copyText(text: string): Promise<boolean> {
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Clipboard API refused (permissions, insecure context): try the legacy path.
    }
  }

  if (typeof document === "undefined") {
    return false;
  }
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.left = "-9999px";
  document.body.appendChild(textarea);
  const previouslyFocused = document.activeElement;
  textarea.select();
  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch {
    copied = false;
  }
  document.body.removeChild(textarea);
  if (previouslyFocused instanceof HTMLElement) {
    previouslyFocused.focus({ preventScroll: true });
  }
  return copied;
}
