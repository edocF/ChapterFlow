import type { ReactNode } from "react";
import { RichText } from "../content/RichText";

export function SynthesisTask({ title, prompt, children }: { title: string; prompt: string; children?: ReactNode }) {
  return (
    <section className="synthesis-task">
      <span className="interaction-index">综合任务</span>
      <h2>{title}</h2>
      <RichText content={prompt} />
      <div>{children}</div>
    </section>
  );
}
