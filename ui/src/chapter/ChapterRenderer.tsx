import { ActionProvider, Renderer, StateProvider, ValidationProvider, VisibilityProvider } from "@json-render/react";
import type { Spec } from "@json-render/core";
import type { ChapterPackage } from "./package-schema";
import { parseChapterPackage } from "./adapter";
import { chapterRegistry } from "./registry";
import { LearningRuntimeProvider, type AssessmentMap, type LearningEventDraft } from "./LearningRuntime";

type ChapterRendererProps = {
  chapter: ChapterPackage;
  assessment: AssessmentMap;
  onEvent?: (event: LearningEventDraft) => void;
  bridge?: string;
  chapterNumber?: number;
  draftScope?: string;
  onStorageError?: () => void;
};

export function ChapterRenderer({ chapter, assessment, onEvent, bridge, chapterNumber, draftScope, onStorageError }: ChapterRendererProps) {
  const parsed = parseChapterPackage(chapter);
  if (!parsed.ok) {
    return (
      <div className="chapter-error" role="alert">
        <strong>这一章暂时无法显示</strong>
        <p>章节结构没有通过安全检查，请稍后重试。</p>
      </div>
    );
  }

  const registry = onEvent ? chapterRegistry : {
    ...chapterRegistry,
    ChoiceQuestion: () => null,
    ConfidenceCheck: () => null,
    ChapterFeedback: () => null,
  };
  return (
    <article className="chapter-document">
      <header className="chapter-header">
        <div className="chapter-meta">
          <span>CHAPTER {String(chapterNumber ?? parsed.chapter.chapter_id.replace(/\D/g, "")).padStart(2, "0")}</span>
          <span>{parsed.chapter.estimated_minutes} 分钟</span>
        </div>
        <h1>{parsed.chapter.title}</h1>
        <p className="chapter-goal"><span>本章目标</span>{parsed.chapter.learning_goal}</p>
        {bridge && <p className="chapter-goal"><span>前章衔接</span>{bridge}</p>}
      </header>

      <StateProvider initialState={{}}>
        <VisibilityProvider>
          <ActionProvider handlers={{}}>
            <ValidationProvider customFunctions={{}}>
              <LearningRuntimeProvider
                chapterId={parsed.chapter.chapter_id}
                chapterVersion={parsed.chapter.version}
                assessment={assessment}
                onEvent={onEvent}
                draftScope={draftScope}
                onStorageError={onStorageError}
              >
                <Renderer spec={parsed.renderSpec as Spec} registry={registry} />
              </LearningRuntimeProvider>
            </ValidationProvider>
          </ActionProvider>
        </VisibilityProvider>
      </StateProvider>
    </article>
  );
}
