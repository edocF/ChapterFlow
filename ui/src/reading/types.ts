import type { AssessmentMap } from "../chapter/LearningRuntime";
import type { ChapterPackage } from "../chapter/package-schema";
import type { RoadmapNode } from "../app/sample-data";

export type RailTab = "companion" | "writer" | "info";

export type DemoFault = "none" | "reply_fail" | "reply_interrupt" | "feedback_fail";

export type PassageKind = "passage" | "question" | "code";

export type PassageRef = {
  id: string;
  chapterId: string;
  chapterVersion: number;
  elementId?: string;
  label: string;
  excerpt: string;
  kind: PassageKind;
};

export type AskInput = {
  kind: PassageKind;
  elementId: string;
  label: string;
  excerpt: string;
};

export type CompanionAnchor = {
  elementId: string;
  label: string;
};

export type CompanionMessage = {
  id: string;
  role: "user" | "companion";
  text: string;
  reference?: PassageRef | null;
  status: "sending" | "complete" | "failed" | "interrupted";
  submissionId: string;
  anchor?: CompanionAnchor | null;
  pendingRetry?: boolean;
};

export type SessionRecord = {
  messages: CompanionMessage[];
  draft: string;
  reference: PassageRef | null;
};

export type FeedbackStatus = "draft" | "sending" | "recorded" | "used" | "failed";

export type FeedbackItem = {
  id: string;
  submissionId: string;
  taskId: string;
  chapterId: string;
  chapterVersion: number;
  body: string;
  userQuestion?: string;
  locationLabel?: string;
  excerpt?: string;
  elementId?: string;
  source: "manual" | "companion" | "annotation";
  status: FeedbackStatus;
  usedInChapter?: number;
  pendingRetry?: boolean;
};

export type NoteDraft = {
  chapterId: string;
  elementId?: string;
  label: string;
  excerpt: string;
  body: string;
  userQuestion?: string;
  source: "annotation" | "companion";
};

export type NoteInput = {
  elementId?: string;
  label: string;
  excerpt: string;
  body?: string;
  userQuestion?: string;
  source: "annotation" | "companion";
};

export type FeedbackPreview = {
  userQuestion: string;
  locationLabel: string;
  body: string;
  chapterId: string;
  chapterVersion: number;
  messageId?: string;
};

export type HandoffState =
  | { phase: "idle" }
  | { phase: "organizing" }
  | { phase: "decided"; reason: string; action: string; outline: string[] }
  | { phase: "generating"; stage: string; reason: string }
  | { phase: "ready"; reason: string; chapterId: string; chapterNumber: number };

export type ChapterLink = {
  id: string;
  number: number;
  title: string;
  unlocked: boolean;
};

export type WorkspaceState = {
  taskId: string;
  chapterId: string;
  chapterByTask: Record<string, string>;
  tab: RailTab;
  sessions: Record<string, SessionRecord>;
  feedbackItems: FeedbackItem[];
  feedbackDraftByTask: Record<string, string>;
  noteDraft: NoteDraft | null;
  preferencesByTask: Record<string, string[]>;
  preview: FeedbackPreview | null;
  handoffByTask: Record<string, HandoffState>;
  unlocked: Record<string, string[]>;
  demoFault: DemoFault;
  busyKey: string | null;
  feedbackBusy: boolean;
  focusComposer: boolean;
};

export type ReadingApi = {
  taskId: string;
  taskTitle: string;
  headerTitle: string;
  chapterId: string;
  chapterVersion: number;
  chapterTitle: string;
  chapterNumber: number;
  bridge: string;
  learningGoal: string;
  estimatedMinutes: number;
  sources: Array<{ title: string; url: string }>;
  tab: RailTab;
  setTab: (tab: RailTab) => void;
  focusComposer: boolean;
  consumeFocus: () => void;
  reference: PassageRef | null;
  clearReference: () => void;
  draft: string;
  setDraft: (value: string) => void;
  messages: CompanionMessage[];
  sending: boolean;
  stopCompanion?: () => void;
  sendCompanion: (text?: string) => void;
  retryCompanion: (submissionId: string) => void;
  ask: (input: AskInput) => void;
  feedbackDraft: string;
  setFeedbackDraft: (value: string) => void;
  feedbackItems: FeedbackItem[];
  feedbackBusy: boolean;
  sendFeedback: () => void;
  retryFeedback: (id: string) => void;
  deleteFeedback: (id: string) => void;
  editFeedback: (id: string) => void;
  saveFeedbackDraft: () => void;
  noteDraft: NoteDraft | null;
  openNote: (input: NoteInput) => void;
  updateNote: (body: string) => void;
  cancelNote: () => void;
  submitNote: () => void;
  preferences: string[];
  togglePreference: (label: string) => void;
  addPreference: (label: string) => void;
  reviseProposal: (note: string) => void;
  preview: FeedbackPreview | null;
  openPreview: (input: FeedbackPreview) => void;
  updatePreview: (patch: Partial<Pick<FeedbackPreview, "userQuestion" | "locationLabel" | "body">>) => void;
  cancelPreview: () => void;
  confirmPreview: () => void;
  handoff: HandoffState;
  generateNext: () => void;
  openReadyChapter: () => void;
  chapters: ChapterLink[];
  switchChapter: (chapterId: string) => void;
  openBook: (taskId: string) => void;
  demoFault: DemoFault;
  setDemoFault: (fault: DemoFault) => void;
  switchTask: () => void;
  switchTaskLabel: string;
  roadmap: RoadmapNode[];
  currentNodeTitle: string;
  chapter: ChapterPackage;
  assessment: AssessmentMap;
  beginHandoff: () => void;
};
