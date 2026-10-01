export type LearningEventType =
  | "interaction_viewed"
  | "answer_changed"
  | "answer_submitted"
  | "answer_evaluated"
  | "hint_opened"
  | "retry_started"
  | "confidence_submitted"
  | "chapter_feedback_submitted"
  | "chapter_completed";

export type LearningEvent = {
  event_id: string;
  occurred_at: string;
  type: LearningEventType;
  learning_task_id: string;
  chapter_id: string;
  chapter_version: number;
  interaction_id: string;
  attempt: number;
  payload: Record<string, unknown>;
};

type LearningEventInput = {
  type: LearningEventType;
  learningTaskId: string;
  chapterId: string;
  chapterVersion: number;
  interactionId: string;
  attempt: number;
  payload: Record<string, unknown>;
};

export function createLearningEvent(input: LearningEventInput): LearningEvent {
  return {
    event_id: crypto.randomUUID(),
    occurred_at: new Date().toISOString(),
    type: input.type,
    learning_task_id: input.learningTaskId,
    chapter_id: input.chapterId,
    chapter_version: input.chapterVersion,
    interaction_id: input.interactionId,
    attempt: input.attempt,
    payload: input.payload,
  };
}
