import { z } from "zod";
import { ProtocolError, request } from "./http";

export const questionSchema = z.object({ id: z.string().min(1), header: z.string().min(1).max(12), question: z.string().min(1).max(600),
  options: z.array(z.object({ label: z.string().min(1).max(80), description: z.string().max(240) })).max(3).optional().default([]) });
export const pendingQuestionSchema = z.object({ request_id: z.string().min(1), questions: z.array(questionSchema).min(1).max(3) });
export const answersSchema = z.record(z.string(), z.object({ answers: z.array(z.string().min(1).max(4000)).length(1) }));
export const questionMessageSchema = pendingQuestionSchema.extend({ kind: z.literal("question"), message_id: z.string(),
  status: z.enum(["waiting", "answered", "cancelled"]), answers: answersSchema.nullable() });
export type PendingQuestion = z.infer<typeof pendingQuestionSchema>;
export type QuestionMessage = z.infer<typeof questionMessageSchema>;
export type UserAnswers = z.infer<typeof answersSchema>;

const endpoint = (bookId: string, requestId: string) => `/books/${encodeURIComponent(bookId)}/questions/${encodeURIComponent(requestId)}`;
export async function saveUserAnswer(bookId: string, requestId: string, answers: UserAnswers) {
  const result = z.object({ request_id: z.string(), saved: z.literal(true), replayed: z.boolean() }).safeParse(
    await request(`${endpoint(bookId, requestId)}/answer`, { method: "POST", body: JSON.stringify({ answers }) }));
  if (!result.success || result.data.request_id !== requestId) throw new ProtocolError();
  return result.data;
}
export async function cancelUserQuestion(bookId: string, requestId: string) {
  const result = z.object({ request_id: z.string(), cancelled: z.literal(true) }).safeParse(
    await request(`${endpoint(bookId, requestId)}/cancel`, { method: "POST" }));
  if (!result.success || result.data.request_id !== requestId) throw new ProtocolError();
  return result.data;
}
