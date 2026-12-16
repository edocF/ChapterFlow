/** Normalize line endings and LaTeX math delimiters outside code spans/fences. */
export function normalizeMarkdown(raw: string): string {
  const normalized = raw.replace(/\r\n?/g, "\n");
  // Split by fenced code blocks (```...```) or inline code (`...`) so code is left untouched.
  const segments = normalized.split(/(```[\s\S]*?```|`[^`\n]+`)/g);
  return segments
    .map((segment, index) => {
      if (index % 2 === 1) return segment;
      // Convert display math \[ ... \] -> $$\n...\n$$
      let next = segment.replace(/\\\[([\s\S]*?)\\\]/g, (_m, inner: string) => `\n$$\n${inner.trim()}\n$$\n`);
      // Convert inline math \( ... \) -> $...$
      next = next.replace(/\\\(([\s\S]*?)\\\)/g, (_m, inner: string) => `$${inner.trim()}$`);
      return next;
    })
    .join("");
}

export function safeHref(href: string | undefined): string | undefined {
  if (!href) return undefined;
  const trimmed = href.trim();
  if (!trimmed) return undefined;
  if (trimmed.startsWith("#") || trimmed.startsWith("/") || trimmed.startsWith("./") || trimmed.startsWith("../")) {
    return trimmed;
  }
  try {
    const url = new URL(trimmed, "https://example.invalid");
    if (url.protocol === "http:" || url.protocol === "https:" || url.protocol === "mailto:") {
      return trimmed;
    }
  } catch {
    return undefined;
  }
  return undefined;
}
