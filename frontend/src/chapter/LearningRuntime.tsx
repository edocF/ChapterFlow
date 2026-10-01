import { createContext, useContext, useMemo, useRef, type ReactNode } from "react";
import { draftStore } from "../events/event-store";
import type { LearningRuntimeEventType } from "../events/learning-events";

export type ChoiceAssessment = {
  kind: "choice";
  correct_option_ids: string[];
  explanation: string;
  allow_retry?: boolean;
};

export type OrderingAssessment = {
  kind: "ordering";
  correct_item_ids: string[];
  explanation: string;
  allow_retry?: boolean;
};

export type MatchingAssessment = {
  kind: "matching";
  correct_pairs: Record<string, string>;
  explanation: string;
  allow_retry?: boolean;
};

export type AssessmentEntry = ChoiceAssessment | OrderingAssessment | MatchingAssessment;
export type AssessmentMap = Record<string, AssessmentEntry>;

export type LearningEventDraft = {
  type: LearningRuntimeEventType;
  chapter_id: string;
  chapter_version: number;
  interaction_id: string;
  attempt: number;
  payload: Record<string, unknown>;
};

type LearningRuntimeValue = {
  assessment: AssessmentMap;
  emit: (type: LearningRuntimeEventType, interactionId: string, attempt: number, payload?: Record<string, unknown>) => void;
  markHintUsed: (interactionId: string) => void;
  wasHintUsed: (interactionId: string) => boolean;
  loadDraft: <T,>(interactionId: string) => T | null;
  saveDraft: (interactionId: string, value: unknown) => void;
  clearDraft: (interactionId: string) => void;
};

const LearningRuntimeContext = createContext<LearningRuntimeValue | null>(null);

type LearningRuntimeProviderProps = {
  chapterId: string;
  chapterVersion: number;
  assessment: AssessmentMap;
  onEvent: (event: LearningEventDraft) => void;
  children: ReactNode;
};

export function LearningRuntimeProvider({
  chapterId,
  chapterVersion,
  assessment,
  onEvent,
  children,
}: LearningRuntimeProviderProps) {
  const hintsUsed = useRef(new Set<string>());

  const value = useMemo<LearningRuntimeValue>(() => ({
    assessment,
    emit(type, interactionId, attempt, payload = {}) {
      onEvent({
        type,
        chapter_id: chapterId,
        chapter_version: chapterVersion,
        interaction_id: interactionId,
        attempt,
        payload,
      });
    },
    markHintUsed(interactionId) {
      hintsUsed.current.add(interactionId);
    },
    wasHintUsed(interactionId) {
      return hintsUsed.current.has(interactionId);
    },
    loadDraft<T>(interactionId: string) {
      return draftStore.load<T>(`${chapterId}:${interactionId}`);
    },
    saveDraft(interactionId, draft) {
      draftStore.save(`${chapterId}:${interactionId}`, draft);
    },
    clearDraft(interactionId) {
      draftStore.remove(`${chapterId}:${interactionId}`);
    },
  }), [assessment, chapterId, chapterVersion, onEvent]);

  return <LearningRuntimeContext.Provider value={value}>{children}</LearningRuntimeContext.Provider>;
}

export function useLearningRuntime() {
  const value = useContext(LearningRuntimeContext);
  if (!value) throw new Error("Interactive chapter modules must be rendered inside LearningRuntimeProvider.");
  return value;
}
