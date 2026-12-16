import { z } from "zod";
import { parseChapterPackage } from "../chapter/adapter";
import type { LearningEventBatchInput } from "../events/learning-events";
import { interactionLearningEventTypes, chapterLearningEventTypes } from "../events/learning-events";
import { HttpError, ProtocolError, request } from "./http";
import { cancelTurn, getTurn, listTurns, parseTurn, startTurn, todos, type Turn } from "./turn-client";
import { pendingQuestionSchema, questionMessageSchema, type PendingQuestion } from "./user-input";

const chapterSummary = z.object({ source_key: z.string(), chapter_id: z.string(), version: z.number().int().positive(),
  title: z.string(), learning_goal: z.string(), estimated_minutes: z.number() });
const warning = z.object({ code: z.string(), path: z.string().optional(), book_id: z.string().optional() });
const summary = z.object({ book_id: z.string().regex(/^[a-f0-9]{32}$/), title: z.string(), book_revision: z.number().int().nonnegative(),
  chapters: z.array(chapterSummary), session_key: z.string().optional() });
const view = summary.extend({ session_key: z.string(), goal: z.string().nullable(), goal_revision: z.string().nullable(),
  roadmap: z.string().nullable(), roadmap_revision: z.string().nullable(), nodes: z.array(z.object({ id: z.string(), title: z.string(), intent: z.string(), notes: z.array(z.string()) })), warnings: z.array(warning) });
const messageSchema = z.union([questionMessageSchema, z.object({ message_id: z.string(), role: z.enum(["user", "assistant"]), content: z.string() })]);
const messagesSchema = z.object({ messages: z.array(messageSchema), next_before: z.string().nullable() });
const fileSchema = z.object({ path: z.string(), content: z.string(), revision: z.string() });
const feedbackReference = z.object({ chapter_id: z.string(), chapter_version: z.number().int().positive(), through_seq: z.number().int().nonnegative() });
const feedbackChoice = z.array(z.object({ id: z.string(), label: z.string() })).optional();
const feedbackView = feedbackReference.extend({ chapter_title: z.string(), is_current_version: z.boolean(),
  book_revision: z.number().int().nonnegative(), event_count: z.number().int().nonnegative(), invalid_event_count: z.number().int().nonnegative(),
  observations: z.array(z.object({ interaction_id: z.string(), question: z.string(), submission_count: z.number(),
    choices: z.object({ options: feedbackChoice, items: feedbackChoice, left: feedbackChoice, right: feedbackChoice }).optional(),
    correct_count: z.number(), incorrect_count: z.number(), invalid_count: z.number(), ungraded_count: z.number(), hint_count: z.number(), retry_count: z.number(),
    submissions: z.array(z.object({ seq: z.number(), attempt: z.number(), answer: z.record(z.string(), z.unknown()),
      evaluation: z.enum(["correct", "incorrect", "invalid", "ungraded"]) })) })),
  feedback: z.array(z.object({ seq: z.number(), difficulty: z.enum(["too_easy", "just_right", "too_hard", "unknown"]), comment: z.string() })),
  coverage: z.object({ truncated: z.boolean(), text_truncated: z.boolean(), omitted_interactions: z.number(),
    omitted_submissions: z.number(), omitted_feedback: z.number() }),
});
const eventFields = { event_id: z.string(), occurred_at: z.string(), chapter_id: z.string(), chapter_version: z.number().int().positive(),
  payload: z.record(z.string(), z.unknown()), seq: z.number().int().nonnegative(), received_at: z.string() };
const eventPageSchema = z.object({ events: z.array(z.union([
  z.object({ ...eventFields, type: z.enum(interactionLearningEventTypes), interaction_id: z.string(), attempt: z.number().int().positive() }),
  z.object({ ...eventFields, type: z.enum(chapterLearningEventTypes) }),
])), next_after: z.number().int().nonnegative() });
export type Book = z.infer<typeof view>;
export type BookSummary = z.infer<typeof summary>;
export type BookMessage = z.infer<typeof messageSchema>;
export type LearningFeedback = z.infer<typeof feedbackView>;
type StartBookInput = { message: string; required_output?: "book"; learning_feedback?: z.infer<typeof feedbackReference>;
  chapter_action?: "append_one"; expected_book_revision?: number };
export type Execution = { todos?: Turn["todos"]; turn: Turn | null; pending: boolean; can_resume: boolean; pending_question?: PendingQuestion | null };
export type EventReceipt = { input_id: string; accepted_event_ids: string[]; inserted_count: number; replayed: boolean };
export type SavedEvent = LearningEventBatchInput["events"][number] & { seq: number; received_at: string };
export type EventPage = { events: SavedEvent[]; next_after: number };
const path = (id: string) => `/books/${encodeURIComponent(id)}`;
const submissionKey = (id: string) => `chapterflow.book-submission.${id}`;
function checked<T>(schema: z.ZodType<T>, value: unknown): T {
  const parsed = schema.safeParse(value);
  if (!parsed.success) throw new ProtocolError();
  return parsed.data;
}
export async function listBooks(signal?: AbortSignal) {
  return checked(z.object({ books: z.array(summary), warnings: z.array(warning) }), await request("/books", { signal }));
}
export async function getBook(id: string, signal?: AbortSignal): Promise<Book> {
  const book = checked(view, await request(path(id), { signal }));
  if (book.book_id !== id || book.session_key !== `livingbook:${id}`) throw new ProtocolError();
  return book;
}
export async function createBook(input: { title: string; goal?: string }): Promise<Book> {
  return checked(view, await request("/books", { method: "POST", body: JSON.stringify(input) }));
}
export async function readBookFile(id: string, file: string, signal?: AbortSignal) {
  return checked(fileSchema, await request(`${path(id)}/files?${new URLSearchParams({ path: file })}`, { signal }));
}
export async function getChapter(id: string, chapterId: string, version?: number, signal?: AbortSignal) {
  const value = await request(`${path(id)}/chapters/${encodeURIComponent(chapterId)}${version === undefined ? "" : `?version=${version}`}`, { signal });
  const parsed = parseChapterPackage(value);
  if (!parsed.ok || parsed.chapter.chapter_id !== chapterId || version !== undefined && parsed.chapter.version !== version) throw new ProtocolError("invalid_chapter");
  return parsed.chapter;
}
export async function getLearningFeedback(id: string, chapterId: string, version: number, signal?: AbortSignal): Promise<LearningFeedback> {
  const query = new URLSearchParams({ chapter_id: chapterId, chapter_version: String(version) });
  const feedback = checked(feedbackView, await request(`${path(id)}/learning-feedback?${query}`, { signal }));
  if (feedback.chapter_id !== chapterId || feedback.chapter_version !== version) throw new ProtocolError();
  return feedback;
}
export async function getMessages(id: string, query: { before_message_id?: string; limit?: number } = {}, signal?: AbortSignal) {
  const params = new URLSearchParams();
  if (query.before_message_id) params.set("before_message_id", query.before_message_id);
  if (query.limit) params.set("limit", String(query.limit));
  return checked(messagesSchema, await request(`${path(id)}/messages${params.size ? `?${params}` : ""}`, { signal }));
}
export async function getExecution(id: string, signal?: AbortSignal): Promise<Execution> {
  const value = checked(z.object({ todos, turn: z.unknown().nullable(), pending: z.boolean(), can_resume: z.boolean(),
    pending_question: pendingQuestionSchema.nullable().optional().default(null) }), await request(`${path(id)}/execution`, { signal }));
  const turn = value.turn == null ? null : parseTurn(value.turn);
  if (turn && turn.session_key !== `livingbook:${id}`) throw new ProtocolError();
  return { ...value, turn };
}
export function hasUnconfirmedSubmission(id: string): boolean { return localStorage.getItem(submissionKey(id)) !== null; }
export function clearUnconfirmedSubmission(id: string) { localStorage.removeItem(submissionKey(id)); }
async function submit(id: string, body: object): Promise<Turn> {
  if (hasUnconfirmedSubmission(id)) throw new ProtocolError("submission_unconfirmed");
  // Persist ambiguity before POST. No request identity is accepted by this server,
  // so a lost response cannot be made safe by inventing an idempotency key.
  localStorage.setItem(submissionKey(id), JSON.stringify({ book_id: id, submitted_at: Date.now() }));
  try {
    const turn = await startTurn(`${path(id)}/turns`, body);
    if (turn.session_key !== `livingbook:${id}`) throw new ProtocolError();
    clearUnconfirmedSubmission(id);
    return turn;
  } catch (error) {
    if (error instanceof HttpError && error.status < 500 || error instanceof HttpError && error.status === 503) {
      clearUnconfirmedSubmission(id); throw error;
    }
    // Status inspection may find ongoing work, but cannot prove which client sent it.
    await Promise.allSettled([getExecution(id), listTurns()]);
    throw new ProtocolError("submission_unconfirmed");
  }
}
export const startBookTurn = (id: string, body: StartBookInput) => submit(id, body);
export const resumeBookTurn = (id: string, questionId?: string) => submit(id, {
  resume: true, ...(questionId === undefined ? {} : { resume_question_id: questionId }),
});
export async function cancelBookTurn(id: string, turnId: string) {
  const turn = await getTurn(turnId);
  if (turn.session_key !== `livingbook:${id}`) throw new ProtocolError();
  return cancelTurn(turnId);
}
export async function updateGoal(id: string, body: { content: string; expected_revision: string; cancel_active?: boolean }) {
  return checked(fileSchema, await request(`${path(id)}/goal`, { method: "PATCH", body: JSON.stringify(body) }));
}
export async function appendEvents(id: string, batch: LearningEventBatchInput): Promise<EventReceipt> {
  return checked(z.object({ input_id: z.string(), accepted_event_ids: z.array(z.string()), inserted_count: z.number().int().nonnegative(), replayed: z.boolean() }),
    await request(`${path(id)}/events`, { method: "POST", body: JSON.stringify(batch) }));
}
export async function getEvents(id: string, query: { after?: number; limit?: number } = {}, signal?: AbortSignal): Promise<EventPage> {
  const params = new URLSearchParams({ after: String(query.after ?? 0), limit: String(query.limit ?? 100) });
  return checked(eventPageSchema, await request(`${path(id)}/events?${params}`, { signal }));
}
export async function recoverBook(id: string, signal?: AbortSignal) {
  const [book, messages, execution] = await Promise.all([getBook(id, signal), getMessages(id, {}, signal), getExecution(id, signal)]);
  return { book, messages, execution, unconfirmed: hasUnconfirmedSubmission(id) };
}
