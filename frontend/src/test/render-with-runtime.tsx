import { render, type RenderOptions } from "@testing-library/react";
import type { ReactElement } from "react";
import { LearningRuntimeProvider, type AssessmentMap, type LearningEventDraft } from "../chapter/LearningRuntime";

export function renderWithRuntime(
  ui: ReactElement,
  options: {
    assessment?: AssessmentMap;
    onEvent?: (event: LearningEventDraft) => void;
    renderOptions?: RenderOptions;
  } = {},
) {
  return render(
    <LearningRuntimeProvider
      chapterId="chapter-01"
      chapterVersion={2}
      assessment={options.assessment ?? {}}
      onEvent={options.onEvent ?? (() => undefined)}
    >
      {ui}
    </LearningRuntimeProvider>,
    options.renderOptions,
  );
}
