import type { AssessmentMap, LearningEventDraft } from "../chapter/LearningRuntime";
import { ChapterRenderer } from "../chapter/ChapterRenderer";
import type { ChapterPackage } from "../chapter/package-schema";
import { ChapterNotes } from "../components/reading/ChapterNotes";
import { ChapterProgress } from "../components/system/ChapterProgress";

export function ChapterPage({
  chapter,
  assessment,
  onEvent,
  bridge,
  current = 2,
  total = 5,
}: {
  chapter: ChapterPackage;
  assessment: AssessmentMap;
  onEvent: (event: LearningEventDraft) => void;
  bridge?: string;
  current?: number;
  total?: number;
}) {
  return (
    <div className="chapter-page">
      <ChapterProgress current={current} total={total} />
      <ChapterNotes />
      <ChapterRenderer key={chapter.chapter_id} chapter={chapter} assessment={assessment} onEvent={onEvent} bridge={bridge} />
    </div>
  );
}
