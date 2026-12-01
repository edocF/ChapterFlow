import type { ReactNode } from "react";

export function SynthesisTask({ title, prompt, children }: { title: string; prompt: string; children?: ReactNode }) {
  return (
    <section className="synthesis-task">
      <span className="interaction-index">综合任务</span>
      <h2>{title}</h2>
      <p>{prompt}</p>
      <div>{children}</div>
    </section>
  );
}
