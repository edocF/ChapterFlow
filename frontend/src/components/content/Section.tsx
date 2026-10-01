import type { ReactNode } from "react";

type SectionProps = {
  title: string;
  purpose?: string;
  label?: string;
  children?: ReactNode;
};

export function Section({ title, purpose, label, children }: SectionProps) {
  return (
    <section className="chapter-section">
      <header className="section-header">
        {label && <span className="section-label">{label}</span>}
        <h2>{title}</h2>
        {purpose && <p>{purpose}</p>}
      </header>
      <div className="section-content">{children}</div>
    </section>
  );
}
