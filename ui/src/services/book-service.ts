import { z } from "zod";
import { parseChapterPackage } from "../chapter/adapter";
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
export type Book = z.infer<typeof view>;
export type BookSummary = z.infer<typeof summary>;
export type BookMessage = z.infer<typeof messageSchema>;
type StartBookInput = { message: string; required_output?: "book";
  chapter_action?: "append_one"; expected_book_revision?: number };
export type Execution = { todos?: Turn["todos"]; turn: Turn | null; pending: boolean; can_resume: boolean; pending_question?: PendingQuestion | null; authoring_locked?: boolean; halted_review?: unknown | null };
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
export async function getMessages(id: string, query: { before_message_id?: string; limit?: number } = {}, signal?: AbortSignal) {
  const params = new URLSearchParams();
  if (query.before_message_id) params.set("before_message_id", query.before_message_id);
  if (query.limit) params.set("limit", String(query.limit));
  return checked(messagesSchema, await request(`${path(id)}/messages${params.size ? `?${params}` : ""}`, { signal }));
}
export async function getExecution(id: string, signal?: AbortSignal): Promise<Execution> {
  const value = checked(z.object({ todos, turn: z.unknown().nullable(), pending: z.boolean(), can_resume: z.boolean(),
    pending_question: pendingQuestionSchema.nullable().optional().default(null),
    authoring_locked: z.boolean().optional(),
    halted_review: z.unknown().nullable().optional() }), await request(`${path(id)}/execution`, { signal }));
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
export async function recoverBook(id: string, signal?: AbortSignal) {
  const [book, messages, execution] = await Promise.all([getBook(id, signal), getMessages(id, {}, signal), getExecution(id, signal)]);
  return { book, messages, execution, unconfirmed: hasUnconfirmedSubmission(id) };
}
