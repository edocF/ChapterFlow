import type { ReactNode } from "react";
import { anchorId } from "../../reading/anchors";

type SectionProps = {
  title: string;
  purpose?: string;
  label?: string;
  children?: ReactNode;
};

export function Section({ title, purpose, label, children }: SectionProps) {
  const id = anchorId("section", title);
  return (
    <section className="chapter-section" id={id} data-block-id={id} data-block-label={title}>
      <header className="section-header">
        {label && <span className="section-label">{label}</span>}
        <h2>{title}</h2>
        {purpose && <p>{purpose}</p>}
      </header>
      <div className="section-content">{children}</div>
    </section>
  );
}
