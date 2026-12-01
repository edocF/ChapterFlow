export function anchorId(prefix: string, title: string) {
  return `block-${prefix}-${title.trim().replace(/\s+/g, "-")}`;
}

export function interactionAnchorId(interactionId: string) {
  return `block-${interactionId}`;
}
