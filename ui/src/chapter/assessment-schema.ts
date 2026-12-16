import { z } from "zod";

const common = { explanation: z.string(), allow_retry: z.boolean().optional() };
export const choiceAssessmentSchema = z.object({
  kind: z.literal("choice"), correct_option_ids: z.array(z.string().min(1)).min(1), ...common,
}).strict();
export const orderingAssessmentSchema = z.object({
  kind: z.literal("ordering"), correct_item_ids: z.array(z.string().min(1)).min(1), ...common,
}).strict();
export const matchingAssessmentSchema = z.object({
  kind: z.literal("matching"), correct_pairs: z.record(z.string(), z.string().min(1)), ...common,
}).strict();
export const assessmentEntrySchema = z.discriminatedUnion("kind", [choiceAssessmentSchema, orderingAssessmentSchema, matchingAssessmentSchema]);
export const assessmentSchema = z.record(z.string(), assessmentEntrySchema);
export type ChoiceAssessment = z.infer<typeof choiceAssessmentSchema>;
export type OrderingAssessment = z.infer<typeof orderingAssessmentSchema>;
export type MatchingAssessment = z.infer<typeof matchingAssessmentSchema>;
export type AssessmentEntry = z.infer<typeof assessmentEntrySchema>;
export type AssessmentMap = z.infer<typeof assessmentSchema>;

export const gradedComponents: Record<string, string> = { ChoiceQuestion: "choice", OrderingTask: "ordering", MatchingTask: "matching" };
export const interactionContainers = ["SynthesisTask"];
export const protectedAssessmentProps = ["answer", "correctAnswer", "correctOptionIds", "correct_order", "correct_pairs", "expectedAnswer", "rubric"];
