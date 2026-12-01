function escapeId(value: string) {
  if (typeof CSS !== "undefined" && typeof CSS.escape === "function") return CSS.escape(value);
  return value.replace(/([^a-zA-Z0-9_-])/g, "\\$1");
}

function flash(element: HTMLElement) {
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  element.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "center" });
  element.classList.add("is-located");
  window.setTimeout(() => element.classList.remove("is-located"), 2000);
}

export function locateInChapter(elementId: string | undefined, excerpt: string) {
  const root = document.querySelector(".chapter-document");
  if (!(root instanceof HTMLElement)) return false;

  if (elementId) {
    const target = root.querySelector(`#${escapeId(elementId)}`);
    if (target instanceof HTMLElement) {
      flash(target);
      return true;
    }
  }

  const needle = excerpt.trim().slice(0, 32);
  if (!needle) return false;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let current = walker.nextNode();
  while (current) {
    if (current.textContent?.includes(needle)) {
      const parent = current.parentElement;
      if (parent) {
        flash(parent);
        return true;
      }
    }
    current = walker.nextNode();
  }
  return false;
}
