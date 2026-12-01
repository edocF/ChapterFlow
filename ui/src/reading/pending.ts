import type { ChapterPackage } from "../chapter/package-schema";
import { eventStore } from "../events/event-store";

const QUESTION_TYPES = new Set(["ChoiceQuestion", "ShortAnswer", "OrderingTask", "MatchingTask"]);

export function countPendingQuestions(chapter: ChapterPackage) {
  const ids = new Set<string>();
  for (const element of Object.values(chapter.render_spec.elements)) {
    if (!QUESTION_TYPES.has(element.type)) continue;
    const interactionId = (element.props as { interaction_id?: unknown }).interaction_id;
    if (typeof interactionId === "string") ids.add(interactionId);
  }

  const done = new Set<string>();
  for (const event of eventStore.list()) {
    if (event.type !== "answer_submitted" || event.chapter_id !== chapter.chapter_id) continue;
    done.add(event.interaction_id);
  }

  let pending = 0;
  for (const id of ids) if (!done.has(id)) pending += 1;
  return pending;
}
