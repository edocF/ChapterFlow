import { createContext, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import { draftStore } from "../events/event-store";
import { isLearningEventType, type LearningRuntimeEventType } from "../events/learning-events";

import type { AssessmentMap } from "./assessment-schema";
export type { ChoiceAssessment, OrderingAssessment, MatchingAssessment, AssessmentEntry, AssessmentMap } from "./assessment-schema";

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
  emit: (type: LearningRuntimeEventType, interactionId: string, attempt: number, payload?: Record<string, unknown>) => boolean;
  eventError: { interactionId: string; text: string } | null;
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
  onEvent?: (event: LearningEventDraft) => void;
  children: ReactNode;
  draftScope?: string;
  onStorageError?: () => void;
};

export function LearningRuntimeProvider({
  chapterId,
  chapterVersion,
  assessment,
  onEvent,
  children,
  draftScope,
  onStorageError,
}: LearningRuntimeProviderProps) {
  const hintsUsed = useRef(new Set<string>());
  const draftCache = useRef(new Map<string, unknown>());
  const reportedStorage = useRef(false);
  const [eventError, setEventError] = useState<LearningRuntimeValue["eventError"]>(null);
  const reportStorage = () => {
    if (!reportedStorage.current) { reportedStorage.current = true; queueMicrotask(() => onStorageError?.()); }
  };

  const value = useMemo<LearningRuntimeValue>(() => ({
    assessment,
    eventError,
    emit(type, interactionId, attempt, payload = {}) {
      if (isLearningEventType(type)) {
        try {
          const serialized = JSON.stringify(payload, (_key, value) => {
            if (typeof value === "number" && !Number.isFinite(value)) throw new Error("nonfinite");
            return value;
          });
          if (new TextEncoder().encode(serialized).length > 8192) throw new Error("size");
        } catch {
          setEventError({ interactionId, text: "回答或反馈内容过长或格式无效，请修改后再提交。" });
          return false;
        }
      }
      setEventError(null);
      onEvent?.({
        type,
        chapter_id: chapterId,
        chapter_version: chapterVersion,
        interaction_id: interactionId,
        attempt,
        payload,
      });
      return true;
    },
    markHintUsed(interactionId) {
      hintsUsed.current.add(interactionId);
    },
    wasHintUsed(interactionId) {
      return hintsUsed.current.has(interactionId);
    },
    loadDraft<T>(interactionId: string) {
      const key = `${draftScope ?? chapterId}:${interactionId}`;
      if (draftCache.current.has(key)) return draftCache.current.get(key) as T | null;
      if (!onEvent) return null;
      try { return draftStore.load<T>(key); } catch { reportStorage(); return null; }
    },
    saveDraft(interactionId, draft) {
      const key = `${draftScope ?? chapterId}:${interactionId}`;
      draftCache.current.set(key, draft);
      if (!onEvent) return;
      try { draftStore.save(key, draft); } catch { reportStorage(); }
    },
    clearDraft(interactionId) {
      const key = `${draftScope ?? chapterId}:${interactionId}`;
      draftCache.current.set(key, null);
      if (!onEvent) return;
      try { draftStore.remove(key); } catch { reportStorage(); }
    },
  }), [assessment, chapterId, chapterVersion, onEvent, draftScope, onStorageError, eventError]);

  return <LearningRuntimeContext.Provider value={value}>{children}</LearningRuntimeContext.Provider>;
}

export function useLearningRuntime() {
  const value = useContext(LearningRuntimeContext);
  if (!value) throw new Error("Interactive chapter modules must be rendered inside LearningRuntimeProvider.");
  return value;
}

export function useOptionalLearningRuntime() {
  return useContext(LearningRuntimeContext);
}

export function LearningEventError({ interactionId }: { interactionId: string }) {
  const runtime = useLearningRuntime();
  return runtime.eventError?.interactionId === interactionId ? <p role="alert">{runtime.eventError.text}</p> : null;
}
