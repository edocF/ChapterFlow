import type { ReactNode } from "react";

export function Stack({ children, gap = "medium" }: { children?: ReactNode; gap?: "small" | "medium" | "large" }) {
  return <div className={`content-stack content-stack--${gap}`}>{children}</div>;
}
