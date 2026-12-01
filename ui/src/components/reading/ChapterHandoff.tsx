import { useEffect } from "react";
import { HandoffActions } from "./HandoffActions";
import { useReadingSession } from "../../reading/ReadingSession";

export function ChapterHandoff() {
  const { handoff } = useReadingSession();

  useEffect(() => {
    if (handoff.phase === "idle") return;
    const node = document.querySelector(".chapter-handoff");
    if (!(node instanceof HTMLElement)) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    node.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "nearest" });
  }, [handoff.phase]);

  if (handoff.phase === "idle") return null;

  return (
    <section className="chapter-handoff" aria-label="下一章安排">
      <p className="eyebrow">编写者</p>
      <HandoffActions />
    </section>
  );
}
