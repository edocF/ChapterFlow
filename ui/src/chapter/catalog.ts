import { defineCatalog } from "@json-render/core";
import { schema } from "@json-render/react/schema";
import { z } from "zod";

const optionSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
}).strict();

const itemSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
}).strict();

const sourceItemSchema = z.object({
  title: z.string().min(1),
  url: z.url(),
  publisher: z.string().optional(),
  note: z.string().optional(),
}).strict();

export const componentSchemas = {
  ChapterRoot: z.object({}).strict(),
  Section: z.object({
    title: z.string().min(1),
    purpose: z.string().optional(),
    label: z.string().optional(),
  }).strict(),
  Stack: z.object({
    gap: z.enum(["small", "medium", "large"]).default("medium"),
  }).strict(),
  Columns: z.object({
    layout: z.enum(["equal", "content_aside"]).default("equal"),
  }).strict(),
  Divider: z.object({
    label: z.string().optional(),
  }).strict(),
  RichText: z.object({
    content: z.string().min(1),
  }).strict(),
  Concept: z.object({
    title: z.string().min(1),
    body: z.string().min(1),
  }).strict(),
  Example: z.object({
    title: z.string().min(1),
    body: z.string().min(1),
    kind: z.enum(["example", "counterexample", "application"]).default("example"),
  }).strict(),
  Callout: z.object({
    tone: z.enum(["note", "tip", "warning", "misconception"]),
    title: z.string().optional(),
    body: z.string().min(1),
  }).strict(),
  Quote: z.object({
    text: z.string().min(1),
    cite: z.string().optional(),
  }).strict(),
  Image: z.object({
    src: z.url(),
    alt: z.string().min(1),
    caption: z.string().optional(),
    attribution: z.string().optional(),
    aspect: z.enum(["wide", "standard", "square", "portrait"]).default("wide"),
  }).strict(),
  CodeBlock: z.object({
    code: z.string(),
    language: z.string().optional(),
    title: z.string().optional(),
  }).strict(),
  InteractiveDemo: z.object({
    title: z.string().min(1).max(120),
    description: z.string().max(600).optional(),
    html: z.string().min(1).max(32000),
    css: z.string().max(16000).optional(),
    javascript: z.string().max(32000).optional(),
    height: z.number().int().min(200).max(900).default(360),
  }).strict(),
  Formula: z.object({
    latex: z.string().min(1),
    label: z.string().optional(),
  }).strict(),
  SourceList: z.object({
    title: z.string().default("资料来源"),
    sources: z.array(sourceItemSchema).min(1),
  }).strict(),
  ChoiceQuestion: z.object({
    prompt: z.string().min(1),
    selection: z.enum(["single", "multiple"]),
    options: z.array(optionSchema).min(2),
    interaction_id: z.string().min(1),
  }).strict(),
  ShortAnswer: z.object({
    prompt: z.string().min(1),
    interaction_id: z.string().min(1),
    placeholder: z.string().optional(),
    min_length: z.number().int().min(0).optional(),
  }).strict(),
  OrderingTask: z.object({
    prompt: z.string().min(1),
    interaction_id: z.string().min(1),
    items: z.array(itemSchema).min(2),
  }).strict(),
  MatchingTask: z.object({
    prompt: z.string().min(1),
    interaction_id: z.string().min(1),
    left: z.array(itemSchema).min(2),
    right: z.array(itemSchema).min(2),
  }).strict(),
  Hint: z.object({
    interaction_id: z.string().min(1),
    label: z.string().default("查看提示"),
    content: z.string().min(1),
  }).strict(),
  InlineFeedback: z.object({
    tone: z.enum(["correct", "incorrect", "pending", "neutral"]),
    title: z.string().min(1),
    body: z.string().min(1),
  }).strict(),
  SynthesisTask: z.object({
    title: z.string().min(1),
    prompt: z.string().min(1),
    interaction_id: z.string().min(1),
  }).strict(),
  ConfidenceCheck: z.object({
    interaction_id: z.string().min(1),
    prompt: z.string().default("你对当前理解有多大把握？"),
  }).strict(),
  ChapterFeedback: z.object({
    interaction_id: z.string().min(1),
    prompt: z.string().default("这一章的学习体验怎么样？"),
  }).strict(),
} as const;

export type ChapterComponentName = keyof typeof componentSchemas;

export const chapterCatalog = defineCatalog(schema, {
  components: {
    ChapterRoot: {
      props: componentSchemas.ChapterRoot,
      slots: ["default"],
      description: "A chapter's single root container.",
    },
    Section: {
      props: componentSchemas.Section,
      slots: ["default"],
      description: "A teaching section with one clear purpose.",
    },
    Stack: {
      props: componentSchemas.Stack,
      slots: ["default"],
      description: "Vertically groups related teaching blocks.",
    },
    Columns: {
      props: componentSchemas.Columns,
      slots: ["default"],
      description: "A limited two-column comparison or content-aside layout.",
    },
    Divider: {
      props: componentSchemas.Divider,
      description: "A quiet divider between chapter movements.",
    },
    RichText: {
      props: componentSchemas.RichText,
      description: "Safe explanatory prose using a Markdown subset.",
    },
    Concept: {
      props: componentSchemas.Concept,
      description: "A central definition or principle the learner should retain.",
    },
    Example: {
      props: componentSchemas.Example,
      description: "An example, counterexample, or application.",
    },
    Callout: {
      props: componentSchemas.Callout,
      description: "A note, tip, warning, or misconception correction.",
    },
    Quote: {
      props: componentSchemas.Quote,
      description: "A brief sourced quotation.",
    },
    Image: {
      props: componentSchemas.Image,
      description: "An instructional image with required alternative text.",
    },
    CodeBlock: {
      props: componentSchemas.CodeBlock,
      description: "Read-only source code. Never executes.",
    },
    InteractiveDemo: {
      props: componentSchemas.InteractiveDemo,
      description: "Agent-authored HTML/CSS/JavaScript experiment, manually started in an isolated iframe. No external resources or host API bridge. Use existing question components for recorded answers.",
    },
    Formula: {
      props: componentSchemas.Formula,
      description: "A static mathematical formula.",
    },
    SourceList: {
      props: componentSchemas.SourceList,
      description: "Chapter sources and further reading.",
    },
    ChoiceQuestion: {
      props: componentSchemas.ChoiceQuestion,
      description: "A single- or multiple-choice evidence interaction.",
    },
    ShortAnswer: {
      props: componentSchemas.ShortAnswer,
      description: "A short open response sent for later evaluation.",
    },
    OrderingTask: {
      props: componentSchemas.OrderingTask,
      description: "An accessible ordering task.",
    },
    MatchingTask: {
      props: componentSchemas.MatchingTask,
      description: "An accessible matching task.",
    },
    Hint: {
      props: componentSchemas.Hint,
      description: "A learner-requested hint whose use is recorded.",
    },
    InlineFeedback: {
      props: componentSchemas.InlineFeedback,
      description: "Explanatory feedback after an interaction.",
    },
    SynthesisTask: {
      props: componentSchemas.SynthesisTask,
      slots: ["default"],
      description: "The final task that integrates the chapter goal.",
    },
    ConfidenceCheck: {
      props: componentSchemas.ConfidenceCheck,
      description: "Captures learner confidence as supporting evidence.",
    },
    ChapterFeedback: {
      props: componentSchemas.ChapterFeedback,
      description: "Captures difficulty and free-form chapter feedback.",
    },
  },
  actions: {},
});

export type ChapterRenderSpec = typeof chapterCatalog._specType;
