import type { ReactNode } from "react";

export function Columns({ children, layout = "equal" }: { children?: ReactNode; layout?: "equal" | "content_aside" }) {
  return <div className={`content-columns content-columns--${layout}`}>{children}</div>;
}
