import { Sparkles } from "lucide-react";
import { RichText } from "./RichText";

export function Concept({ title, body }: { title: string; body: string }) {
  return (
    <aside className="concept-block">
      <div className="block-icon" aria-hidden="true"><Sparkles size={16} /></div>
      <div>
        <span className="block-kicker">核心概念</span>
        <h3>{title}</h3>
        <RichText content={body} />
      </div>
    </aside>
  );
}
