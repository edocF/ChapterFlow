import { z } from "zod";
import type { ChapterRenderSpec } from "./catalog";
import { assessmentSchema } from "./assessment-schema";

const renderElementEnvelopeSchema = z.object({
  type: z.string().min(1),
  props: z.record(z.string(), z.unknown()),
  children: z.array(z.string()).default([]),
}).strict();

const renderSpecEnvelopeSchema = z.object({
  root: z.string().min(1),
  elements: z.record(z.string(), renderElementEnvelopeSchema),
}).strict();

const sourceSchema = z.object({
  source_id: z.string().optional(),
  title: z.string().min(1),
  url: z.url(),
}).passthrough();

export const chapterPackageSchema = z.object({
  schema_version: z.literal("chapter-package-v1"),
  chapter_id: z.string().min(1),
  version: z.number().int().positive(),
  title: z.string().min(1),
  learning_goal: z.string().min(1),
  estimated_minutes: z.number().int().min(1).max(90),
  render_spec: renderSpecEnvelopeSchema,
  assessment: assessmentSchema,
  sources: z.array(sourceSchema),
  handoff: z.object({
    summary: z.string().min(1),
    next_focus: z.string().min(1),
  }).passthrough(),
  warnings: z.array(z.string()).optional(),
});

type ParsedEnvelope = z.infer<typeof chapterPackageSchema>;

export type ChapterPackage = Omit<ParsedEnvelope, "render_spec"> & {
  render_spec: ChapterRenderSpec;
};
