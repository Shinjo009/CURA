/** Keep text the member has already seen. A later payload may only extend it. */
export function finalizeVisibleAnswer(visible: string, finalAnswer: string | null | undefined): string {
  const shown = visible || "";
  const next = finalAnswer || "";
  if (!shown) return next;
  if (next.startsWith(shown)) return next;
  return shown;
}
