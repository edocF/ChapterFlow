export const interactionLearningEventTypes = [
  "answer_submitted",
  "hint_opened",
  "retry_started",
  "confidence_submitted",
] as const;

export const chapterLearningEventTypes = [
  "chapter_feedback_submitted",
  "chapter_completed",
] as const;

export type InteractionLearningEventType = typeof interactionLearningEventTypes[number];
export type ChapterLearningEventType = typeof chapterLearningEventTypes[number];
export type LearningEventType = InteractionLearningEventType | ChapterLearningEventType;

/** 仅供当前页面交互使用，不会作为学习证据发送给后端。 */
export type LocalLearningEventType = "answer_changed" | "answer_evaluated";
export type LearningRuntimeEventType = LearningEventType | LocalLearningEventType;

type LearningEventBase = {
  event_id: string;
  occurred_at: string;
  chapter_id: string;
  chapter_version: number;
  payload: Record<string, unknown>;
};

export type InteractionLearningEvent = LearningEventBase & {
  type: InteractionLearningEventType;
  interaction_id: string;
  attempt: number;
};

export type ChapterLearningEvent = LearningEventBase & {
  type: ChapterLearningEventType;
};

export type LearningEvent = InteractionLearningEvent | ChapterLearningEvent;

export type LearningEventBatchInput = {
  input_id: string;
  events: LearningEvent[];
};

type InteractionLearningEventInput = {
  type: InteractionLearningEventType;
  chapterId: string;
  chapterVersion: number;
  interactionId: string;
  attempt: number;
  payload: Record<string, unknown>;
};

type ChapterLearningEventInput = {
  type: ChapterLearningEventType;
  chapterId: string;
  chapterVersion: number;
  payload: Record<string, unknown>;
};

export function isInteractionLearningEventType(value: string): value is InteractionLearningEventType {
  return (interactionLearningEventTypes as readonly string[]).includes(value);
}

export function isChapterLearningEventType(value: string): value is ChapterLearningEventType {
  return (chapterLearningEventTypes as readonly string[]).includes(value);
}

export function isLearningEventType(value: string): value is LearningEventType {
  return isInteractionLearningEventType(value) || isChapterLearningEventType(value);
}

export function createLearningEvent(input: InteractionLearningEventInput): InteractionLearningEvent;
export function createLearningEvent(input: ChapterLearningEventInput): ChapterLearningEvent;
export function createLearningEvent(
  input: InteractionLearningEventInput | ChapterLearningEventInput,
): LearningEvent {
  const base = {
    event_id: crypto.randomUUID(),
    occurred_at: new Date().toISOString(),
    chapter_id: input.chapterId,
    chapter_version: input.chapterVersion,
    payload: input.payload,
  };

  if (isInteractionLearningEventType(input.type)) {
    const interactionInput = input as InteractionLearningEventInput;
    return {
      ...base,
      type: interactionInput.type,
      interaction_id: interactionInput.interactionId,
      attempt: interactionInput.attempt,
    };
  }

  return { ...base, type: input.type };
}
