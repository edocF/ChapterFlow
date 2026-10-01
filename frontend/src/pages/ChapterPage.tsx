import type { AssessmentMap, LearningEventDraft } from "../chapter/LearningRuntime";
import { ChapterRenderer } from "../chapter/ChapterRenderer";
import type { ChapterPackage } from "../chapter/package-schema";
import { ChapterProgress } from "../components/system/ChapterProgress";

export function ChapterPage({
  chapter,
  assessment,
  onEvent,
}: {
  chapter: ChapterPackage;
  assessment: AssessmentMap;
  onEvent: (event: LearningEventDraft) => void;
}) {
  return (
    <div className="chapter-page">
      <ChapterProgress current={2} total={5} />
      <ChapterRenderer chapter={chapter} assessment={assessment} onEvent={onEvent} />
    </div>
  );
}
