import type { ReactNode } from "react";

export function ChapterRoot({ children }: { children?: ReactNode }) {
  return <div className="chapter-body">{children}</div>;
}
