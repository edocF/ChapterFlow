import { useEffect, useMemo, useRef, useState } from "react";
import type { DemoTask } from "../app/sample-data";
import { allTasks, findTask } from "./library";
import { demoAcceptFeedback, demoCompanionReply, type CompanionReply } from "../services/agent-conversations";
import { liveAgentEnabled, liveCompanionReply, restoreLiveCompanion, stopLiveCompanion } from "../services/live-companion";
import type {
  CompanionMessage,
  DemoFault,
  FeedbackItem,
  FeedbackPreview,
  HandoffState,
  NoteInput,
  PassageRef,
  ReadingApi,
  SessionRecord,
  WorkspaceState,
} from "./types";
import { loadScroll, loadWorkspaceRaw, saveScroll, saveWorkspace } from "./workspace-store";

const STAGES = ["正在核对资料", "正在组织本章", "正在检查互动"];

function taskOutline(task: DemoTask) {
  const lines = (task.nextOutline ?? []).map((item) => item.trim()).filter(Boolean).slice(0, 5);
  return lines.length > 0 ? lines : [task.nextAction];
}

function reviseProposalCopy(reason: string, outline: string[], note: string) {
  const origin = reason.split("\n\n")[0] ?? reason;
  if (note === "太简单了") {
    const lead = "先用一个更小的例子热身";
    return {
      reason: `${origin}\n\n已调整：起点再往前放一小节。`,
      outline: [lead, ...outline.filter((item) => item !== lead)].slice(0, 5),
    };
  }
  if (note === "换个例子") {
    return {
      reason: `${origin}\n\n已调整：例子换成你更熟悉的场景。`,
      outline: outline.map((item, index) => (index === 0 ? `${item.replace(/（换成熟悉的例子）$/, "")}（换成熟悉的例子）` : item)),
    };
  }
  if (note === "多给代码") {
    const extra = "旁边放两段可以对照的代码";
    return {
      reason: `${origin}\n\n已调整：这一章多放可以对照的代码。`,
      outline: outline.includes(extra) ? outline : [...outline, extra].slice(0, 5),
    };
  }
  if (note === "每章短一点") {
    return {
      reason: `${origin}\n\n已调整：这一章只留三个小节。`,
      outline: outline.slice(0, 3),
    };
  }
  return {
    reason: `${origin}\n\n已按你的话调整：${note}`,
    outline,
  };
}

function createId() {
  return crypto.randomUUID();
}

function blankSession(): SessionRecord {
  return { messages: [], draft: "", reference: null };
}

function taskDefaults() {
  const unlocked: Record<string, string[]> = {};
  const chapterByTask: Record<string, string> = {};
  const handoffByTask: Record<string, HandoffState> = {};
  for (const task of allTasks()) {
    const first = task.chapters[0].chapter.chapter_id;
    unlocked[task.id] = [first];
    chapterByTask[task.id] = first;
    handoffByTask[task.id] = { phase: "idle" };
  }
  return { unlocked, chapterByTask, handoffByTask };
}

function createInitialState(): WorkspaceState {
  const defaults = taskDefaults();
  return {
    taskId: "economics",
    chapterId: "chapter-02",
    chapterByTask: defaults.chapterByTask,
    tab: "companion",
    sessions: {},
    feedbackItems: [],
    feedbackDraftByTask: {},
    noteDraft: null,
    preferencesByTask: {},
    preview: null,
    handoffByTask: defaults.handoffByTask,
    unlocked: defaults.unlocked,
    demoFault: "none",
    busyKey: null,
    feedbackBusy: false,
    focusComposer: false,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function asPassage(value: unknown): PassageRef | null {
  if (!isRecord(value)) return null;
  if (typeof value.id !== "string" || typeof value.chapterId !== "string" || typeof value.chapterVersion !== "number") return null;
  if (typeof value.label !== "string" || typeof value.excerpt !== "string") return null;
  if (value.kind !== "passage" && value.kind !== "question" && value.kind !== "code") return null;
  return {
    id: value.id,
    chapterId: value.chapterId,
    chapterVersion: value.chapterVersion,
    elementId: typeof value.elementId === "string" ? value.elementId : undefined,
    label: value.label,
    excerpt: value.excerpt,
    kind: value.kind,
  };
}

function asMessage(value: unknown): CompanionMessage | null {
  if (!isRecord(value)) return null;
  if (value.role !== "user" && value.role !== "companion") return null;
  if (typeof value.id !== "string" || typeof value.text !== "string" || typeof value.submissionId !== "string") return null;
  if (value.status !== "sending" && value.status !== "complete" && value.status !== "failed" && value.status !== "interrupted") return null;
  const anchor = isRecord(value.anchor) && typeof value.anchor.elementId === "string" && typeof value.anchor.label === "string"
    ? { elementId: value.anchor.elementId, label: value.anchor.label }
    : null;
  return {
    id: value.id,
    role: value.role,
    text: value.text,
    reference: asPassage(value.reference),
    status: value.status === "sending" ? "failed" : value.status,
    submissionId: value.submissionId,
    anchor,
    pendingRetry: value.status === "sending" || value.pendingRetry === true,
  };
}

function asHandoff(value: unknown): HandoffState {
  if (!isRecord(value)) return { phase: "idle" };
  if (value.phase === "idle" || value.phase === "organizing") return { phase: value.phase };
  if (value.phase === "decided" && typeof value.reason === "string" && typeof value.action === "string") {
    const outline = Array.isArray(value.outline)
      ? value.outline.filter((item): item is string => typeof item === "string" && item.trim().length > 0)
      : [];
    return { phase: "decided", reason: value.reason, action: value.action, outline };
  }
  if (value.phase === "generating" && typeof value.stage === "string" && typeof value.reason === "string") {
    return { phase: "generating", stage: value.stage, reason: value.reason };
  }
  if (value.phase === "ready" && typeof value.reason === "string" && typeof value.chapterId === "string" && typeof value.chapterNumber === "number") {
    return { phase: "ready", reason: value.reason, chapterId: value.chapterId, chapterNumber: value.chapterNumber };
  }
  return { phase: "idle" };
}

function asFeedback(value: unknown): FeedbackItem | null {
  if (!isRecord(value)) return null;
  if (typeof value.id !== "string" || typeof value.submissionId !== "string" || typeof value.taskId !== "string") return null;
  if (typeof value.chapterId !== "string" || typeof value.chapterVersion !== "number" || typeof value.body !== "string") return null;
  if (value.source !== "manual" && value.source !== "companion" && value.source !== "annotation") return null;
  if (value.status !== "draft" && value.status !== "sending" && value.status !== "recorded" && value.status !== "used" && value.status !== "failed") return null;
  return {
    id: value.id,
    submissionId: value.submissionId,
    taskId: value.taskId,
    chapterId: value.chapterId,
    chapterVersion: value.chapterVersion,
    body: value.body,
    userQuestion: typeof value.userQuestion === "string" ? value.userQuestion : undefined,
    locationLabel: typeof value.locationLabel === "string" ? value.locationLabel : undefined,
    excerpt: typeof value.excerpt === "string" ? value.excerpt : undefined,
    elementId: typeof value.elementId === "string" ? value.elementId : undefined,
    source: value.source,
    status: value.status === "sending" ? "failed" : value.status,
    usedInChapter: typeof value.usedInChapter === "number" ? value.usedInChapter : undefined,
    pendingRetry: value.status === "sending" || value.pendingRetry === true,
  };
}

function asFault(value: unknown): WorkspaceState["demoFault"] {
  if (value === "reply_fail" || value === "reply_interrupt" || value === "feedback_fail") return value;
  return "none";
}

function asTab(value: unknown): WorkspaceState["tab"] {
  if (value === "writer" || value === "info") return value;
  return "companion";
}

function stringList(value: unknown) {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function knownTaskId(value: unknown) {
  return typeof value === "string" && allTasks().some((task) => task.id === value) ? value : null;
}

function normalizeWorkspace(raw: unknown): WorkspaceState | null {
  const taskId = isRecord(raw) ? knownTaskId(raw.taskId) : null;
  if (!isRecord(raw) || !taskId) return null;
  const initial = createInitialState();
  const sessions: WorkspaceState["sessions"] = {};
  if (isRecord(raw.sessions)) {
    for (const [key, value] of Object.entries(raw.sessions)) {
      if (!isRecord(value)) continue;
      sessions[key] = {
        draft: typeof value.draft === "string" ? value.draft : "",
        reference: asPassage(value.reference),
        messages: Array.isArray(value.messages) ? value.messages.map(asMessage).filter((item): item is CompanionMessage => Boolean(item)) : [],
      };
    }
  }

  const unlocked = { ...initial.unlocked };
  const chapterByTask = { ...initial.chapterByTask };
  const handoffByTask = { ...initial.handoffByTask };
  if (isRecord(raw.unlocked)) {
    for (const task of allTasks()) {
      const first = task.chapters[0].chapter.chapter_id;
      unlocked[task.id] = Array.from(new Set([first, ...stringList(raw.unlocked[task.id])]));
    }
  }
  if (isRecord(raw.chapterByTask)) {
    for (const task of allTasks()) {
      const saved = raw.chapterByTask[task.id];
      if (typeof saved === "string" && saved) chapterByTask[task.id] = saved;
    }
  }
  if (isRecord(raw.handoffByTask)) {
    for (const task of allTasks()) handoffByTask[task.id] = asHandoff(raw.handoffByTask[task.id]);
  }
  const requestedChapter = typeof raw.chapterId === "string" ? raw.chapterId : chapterByTask[taskId];
  const task = findTask(taskId);
  const chapterKnown = task.chapters.some((item) => item.chapter.chapter_id === requestedChapter);
  const chapterId = chapterKnown && (unlocked[taskId] ?? []).includes(requestedChapter) ? requestedChapter : task.chapters[0].chapter.chapter_id;
  const feedbackDraftByTask: Record<string, string> = {};
  if (isRecord(raw.feedbackDraftByTask)) {
    for (const [key, value] of Object.entries(raw.feedbackDraftByTask)) {
      if (typeof value === "string") feedbackDraftByTask[key] = value;
    }
  }
  const preferencesByTask: Record<string, string[]> = {};
  if (isRecord(raw.preferencesByTask)) {
    for (const [key, value] of Object.entries(raw.preferencesByTask)) {
      preferencesByTask[key] = stringList(value);
    }
  }

  return {
    ...initial,
    taskId,
    chapterId,
    chapterByTask: { ...chapterByTask, [taskId]: chapterId },
    tab: asTab(raw.tab),
    sessions,
    feedbackItems: Array.isArray(raw.feedbackItems) ? raw.feedbackItems.map(asFeedback).filter((item): item is FeedbackItem => Boolean(item)) : [],
    feedbackDraftByTask,
    noteDraft: null,
    preferencesByTask,
    preview: null,
    handoffByTask,
    unlocked,
    demoFault: asFault(raw.demoFault),
    busyKey: null,
    feedbackBusy: false,
    focusComposer: false,
  };
}

function loadInitialState() {
  return normalizeWorkspace(loadWorkspaceRaw()) ?? createInitialState();
}

function sessionKey(taskId: string, chapterId: string) {
  const task = findTask(taskId);
  const version = task.chapters.find((item) => item.chapter.chapter_id === chapterId)?.chapter.version ?? 1;
  return `${taskId}:${chapterId}:${version}`;
}

function chapterEntry(task: DemoTask, chapterId: string) {
  return task.chapters.find((item) => item.chapter.chapter_id === chapterId) ?? task.chapters[0];
}

function applyCompanionResult(state: WorkspaceState, key: string, submissionId: string, reply: CompanionReply): WorkspaceState {
  const session = state.sessions[key] ?? blankSession();
  const sent = session.messages.find((message) => message.role === "user" && message.submissionId === submissionId);
  const messages = session.messages.map((message) => {
    if (message.role !== "user" || message.submissionId !== submissionId) return message;
    return reply.status === "failed"
      ? { ...message, status: "failed" as const, pendingRetry: false }
      : { ...message, status: "complete" as const, pendingRetry: false };
  });

  let nextMessages = messages;
  if (reply.status !== "failed") {
    const companion: CompanionMessage = {
      id: createId(),
      role: "companion",
      text: reply.text,
      status: reply.status === "interrupted" ? "interrupted" : "complete",
      submissionId,
      anchor: reply.status === "complete" ? reply.anchor : null,
      reference: sent?.reference ?? null,
    };
    const existing = messages.find((message) => message.role === "companion" && message.submissionId === submissionId);
    nextMessages = existing
      ? messages.map((message) => (message.id === existing.id ? { ...companion, id: existing.id } : message))
      : [...messages, companion];
  }

  const keepDraft = reply.status === "failed" || session.draft.trim() !== (sent?.text ?? "");
  return {
    ...state,
    busyKey: state.busyKey === key ? null : state.busyKey,
    sessions: {
      ...state.sessions,
      [key]: {
        ...session,
        messages: nextMessages,
        draft: keepDraft ? session.draft : "",
        reference: keepDraft ? session.reference : null,
      },
    },
  };
}

export function useWorkspace(surface: "chapter" | "progress" | "create" | "home"): ReadingApi {
  const [state, setState] = useState(loadInitialState);
  const stateRef = useRef(state);
  stateRef.current = state;
  const mounted = useRef(true);

  useEffect(() => {
    if (!liveAgentEnabled) return;
    let disposed = false;
    const key = sessionKey(state.taskId, state.chapterId);
    const close = restoreLiveCompanion(state.taskId, state.chapterId, (history, running) => {
      if (disposed) return;
      let submissionId = "restored";
      const messages: CompanionMessage[] = history.map((item) => {
        if (item.role === "user") submissionId = item.submissionId ?? `restored-${item.id}`;
        return { id: item.id, role: item.role === "user" ? "user" : "companion",
          text: item.content, submissionId,
          status: item.interrupted ? "interrupted" : running && item === history.at(-1) ? "sending" : "complete" };
      });
      setState((current) => ({ ...current, busyKey: running ? key : current.busyKey === key ? null : current.busyKey,
        sessions: { ...current.sessions, [key]: { ...(current.sessions[key] ?? blankSession()), messages } } }));
    });
    return () => { disposed = true; close(); };
  }, [state.taskId, state.chapterId]);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    saveWorkspace(state);
  }, [state]);

  const phaseKey = Object.entries(state.handoffByTask).map(([id, handoff]) => `${id}:${handoff.phase}`).join("|");

  useEffect(() => {
    const timers: number[] = [];
    for (const [taskId, handoff] of Object.entries(stateRef.current.handoffByTask)) {
      if (handoff.phase === "organizing") {
        timers.push(window.setTimeout(() => {
          const task = findTask(taskId);
          setState((current) => {
            const latest = current.handoffByTask[taskId];
            if (!latest || latest.phase !== "organizing") return current;
            return {
              ...current,
              handoffByTask: {
                ...current.handoffByTask,
                [taskId]: { phase: "decided", reason: task.nextReason, action: task.nextAction, outline: taskOutline(task) },
              },
            };
          });
        }, 500));
      }
      if (handoff.phase === "generating") {
        let index = 0;
        timers.push(window.setInterval(() => {
          index += 1;
          if (index >= STAGES.length) {
            const task = findTask(taskId);
            const next = task.chapters.find((item) => item.chapter.chapter_id === task.nextChapterId);
            setState((current) => {
              const latest = current.handoffByTask[taskId];
              if (!latest || latest.phase !== "generating") return current;
              return {
                ...current,
                handoffByTask: {
                  ...current.handoffByTask,
                  [taskId]: {
                    phase: "ready",
                    reason: latest.reason,
                    chapterId: task.nextChapterId,
                    chapterNumber: next?.number ?? 1,
                  },
                },
                feedbackItems: current.feedbackItems.map((item) => (
                  item.taskId === taskId && item.status === "recorded"
                    ? { ...item, status: "used", usedInChapter: next?.number }
                    : item
                )),
              };
            });
            return;
          }
          const stage = STAGES[index] ?? STAGES[0];
          setState((current) => {
            const latest = current.handoffByTask[taskId];
            if (!latest || latest.phase !== "generating") return current;
            return {
              ...current,
              handoffByTask: {
                ...current.handoffByTask,
                [taskId]: { ...latest, stage },
              },
            };
          });
        }, 650));
      }
    }
    return () => {
      for (const timer of timers) {
        window.clearTimeout(timer);
        window.clearInterval(timer);
      }
    };
  }, [phaseKey]);

  useEffect(() => {
    if (surface === "create" || surface === "home") return;
    const main = document.querySelector(".reading-canvas");
    if (!(main instanceof HTMLElement)) return;
    const taskId = stateRef.current.taskId;
    const chapterId = stateRef.current.chapterId;
    const key = surface === "chapter" ? `${taskId}:${chapterId}` : surface;
    main.scrollTop = loadScroll(key);
    let frame = 0;
    const onScroll = () => {
      window.cancelAnimationFrame(frame);
      frame = window.requestAnimationFrame(() => saveScroll(key, main.scrollTop));
    };
    main.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      window.cancelAnimationFrame(frame);
      main.removeEventListener("scroll", onScroll);
    };
  }, [surface, state.taskId, state.chapterId]);

  return useMemo(() => {
    const task = findTask(state.taskId);
    const entry = chapterEntry(task, state.chapterId);
    const key = sessionKey(state.taskId, entry.chapter.chapter_id);
    const session = state.sessions[key] ?? blankSession();
    const unlocked = new Set(state.unlocked[task.id] ?? []);
    const node = task.roadmap.find((item) => item.id === entry.nodeId);
    const other = state.taskId === "economics" ? findTask("async") : findTask("economics");

    const patchSession = (current: WorkspaceState, update: (session: SessionRecord) => SessionRecord) => {
      const currentKey = sessionKey(current.taskId, current.chapterId);
      const currentSession = current.sessions[currentKey] ?? blankSession();
      return {
        ...current,
        sessions: { ...current.sessions, [currentKey]: update(currentSession) },
      };
    };

    const queueReply = (replyKey: string, submissionId: string, text: string, reference: PassageRef | null, retry = false) => {
      if (liveAgentEnabled) {
        void liveCompanionReply({ taskId: task.id, chapterId: entry.chapter.chapter_id,
          messageId: submissionId, text, retry, context: { chapter: entry.chapter, reference } }, (partial) => {
          if (!mounted.current) return;
          setState((current) => {
            const session = current.sessions[replyKey] ?? blankSession();
            const existing = session.messages.find((item) => item.role === "companion" && item.submissionId === submissionId);
            const streamed: CompanionMessage = { id: existing?.id ?? createId(), role: "companion",
              text: partial, status: "sending", submissionId, reference, anchor: null };
            return { ...current, sessions: { ...current.sessions, [replyKey]: { ...session,
              messages: existing ? session.messages.map((item) => item.id === existing.id ? streamed : item)
                : [...session.messages, streamed] } } };
          });
        }).then((reply) => {
          if (mounted.current) setState((current) => applyCompanionResult(current, replyKey, submissionId, reply));
        });
        return;
      }
      window.setTimeout(() => {
        if (!mounted.current) return;
        const reply = demoCompanionReply({
          chapterId: replyKey.split(":")[1] ?? "",
          text,
          reference,
          fault: stateRef.current.demoFault,
        });
        setState((current) => applyCompanionResult(current, replyKey, submissionId, reply));
      }, 400);
    };

    const finishFeedback = (submissionId: string, body: string) => {
      window.setTimeout(() => {
        if (!mounted.current) return;
        const accepted = demoAcceptFeedback(stateRef.current.demoFault);
        setState((current) => ({
          ...current,
          feedbackBusy: false,
          feedbackItems: current.feedbackItems.map((item) => (
            item.submissionId === submissionId
              ? { ...item, status: accepted ? "recorded" : "failed", pendingRetry: false }
              : item
          )),
          feedbackDraftByTask: accepted && current.feedbackDraftByTask[current.taskId]?.trim() === body
            ? { ...current.feedbackDraftByTask, [current.taskId]: "" }
            : current.feedbackDraftByTask,
        }));
      }, 400);
    };

    return {
      taskId: task.id,
      taskTitle: task.title,
      headerTitle: `${task.title} · 第 ${entry.number} 章`,
      chapterId: entry.chapter.chapter_id,
      chapterVersion: entry.chapter.version,
      chapterTitle: entry.chapter.title,
      chapterNumber: entry.number,
      bridge: entry.bridge,
      learningGoal: entry.chapter.learning_goal,
      estimatedMinutes: entry.chapter.estimated_minutes,
      sources: entry.chapter.sources.map((source) => ({ title: source.title, url: source.url })),
      tab: state.tab,
      setTab: (tab) => setState((current) => ({ ...current, tab })),
      focusComposer: state.focusComposer,
      consumeFocus: () => setState((current) => (current.focusComposer ? { ...current, focusComposer: false } : current)),
      reference: session.reference,
      clearReference: () => setState((current) => patchSession(current, (item) => ({ ...item, reference: null }))),
      draft: session.draft,
      setDraft: (value) => setState((current) => patchSession(current, (item) => ({ ...item, draft: value }))),
      messages: session.messages,
      sending: state.busyKey === key,
      stopCompanion: liveAgentEnabled ? () => stopLiveCompanion(task.id, entry.chapter.chapter_id) : undefined,
      sendCompanion: (override) => {
        const current = stateRef.current;
        const currentKey = sessionKey(current.taskId, current.chapterId);
        const currentSession = current.sessions[currentKey] ?? blankSession();
        const text = (override ?? currentSession.draft).trim();
        if (!text || current.busyKey === currentKey) return;
        const submissionId = createId();
        const message: CompanionMessage = {
          id: createId(),
          role: "user",
          text,
          reference: currentSession.reference,
          status: "sending",
          submissionId,
        };
        setState((latest) => {
          const latestKey = sessionKey(latest.taskId, latest.chapterId);
          const latestSession = latest.sessions[latestKey] ?? blankSession();
          return {
            ...latest,
            busyKey: latestKey,
            sessions: {
              ...latest.sessions,
              [latestKey]: { ...latestSession, messages: [...latestSession.messages, message] },
            },
          };
        });
        queueReply(currentKey, submissionId, text, currentSession.reference);
      },
      retryCompanion: (submissionId) => {
        const current = stateRef.current;
        const currentKey = sessionKey(current.taskId, current.chapterId);
        const currentSession = current.sessions[currentKey] ?? blankSession();
        const message = currentSession.messages.find((item) => item.role === "user" && item.submissionId === submissionId);
        if (!message || current.busyKey === currentKey) return;
        setState((latest) => {
          const latestSession = latest.sessions[currentKey] ?? blankSession();
          return {
            ...latest,
            busyKey: currentKey,
            sessions: {
              ...latest.sessions,
              [currentKey]: {
                ...latestSession,
                messages: latestSession.messages
                  .filter((item) => !(item.role === "companion" && item.submissionId === submissionId))
                  .map((item) => (item.id === message.id ? { ...item, status: "sending", pendingRetry: false } : item)),
              },
            },
          };
        });
        queueReply(currentKey, submissionId, message.text, message.reference ?? null, true);
      },
      ask: (input) => setState((current) => {
        const currentKey = sessionKey(current.taskId, current.chapterId);
        const currentSession = current.sessions[currentKey] ?? blankSession();
        const version = chapterEntry(findTask(current.taskId), current.chapterId).chapter.version;
        const reference: PassageRef = {
          id: createId(),
          chapterId: current.chapterId,
          chapterVersion: version,
          elementId: input.elementId,
          label: input.label,
          excerpt: input.excerpt,
          kind: input.kind,
        };
        return {
          ...current,
          tab: "companion",
          focusComposer: true,
          sessions: { ...current.sessions, [currentKey]: { ...currentSession, reference } },
        };
      }),
      feedbackDraft: state.feedbackDraftByTask[task.id] ?? "",
      setFeedbackDraft: (value) => setState((current) => ({
        ...current,
        feedbackDraftByTask: { ...current.feedbackDraftByTask, [current.taskId]: value },
      })),
      feedbackItems: state.feedbackItems.filter((item) => item.taskId === task.id),
      feedbackBusy: state.feedbackBusy,
      sendFeedback: () => {
        const current = stateRef.current;
        const body = (current.feedbackDraftByTask[current.taskId] ?? "").trim();
        if (!body || current.feedbackBusy) return;
        const version = chapterEntry(findTask(current.taskId), current.chapterId).chapter.version;
        const submissionId = createId();
        const item: FeedbackItem = {
          id: createId(),
          submissionId,
          taskId: current.taskId,
          chapterId: current.chapterId,
          chapterVersion: version,
          body,
          source: "manual",
          status: "sending",
        };
        setState((latest) => ({ ...latest, feedbackBusy: true, feedbackItems: [...latest.feedbackItems, item] }));
        finishFeedback(submissionId, body);
      },
      retryFeedback: (id) => {
        const current = stateRef.current;
        const item = current.feedbackItems.find((entryItem) => entryItem.id === id && entryItem.taskId === current.taskId);
        if (!item || current.feedbackBusy || (item.status !== "failed" && !item.pendingRetry)) return;
        setState((latest) => ({
          ...latest,
          feedbackBusy: true,
          feedbackItems: latest.feedbackItems.map((entryItem) => (
            entryItem.id === id ? { ...entryItem, status: "sending", pendingRetry: false } : entryItem
          )),
        }));
        finishFeedback(item.submissionId, item.body);
      },
      deleteFeedback: (id) => setState((current) => ({
        ...current,
        feedbackItems: current.feedbackItems.filter((item) => !(item.id === id && item.status !== "sending")),
      })),
      editFeedback: (id) => setState((current) => {
        const item = current.feedbackItems.find((entryItem) => entryItem.id === id && entryItem.status === "draft");
        if (!item) return current;
        return {
          ...current,
          feedbackDraftByTask: { ...current.feedbackDraftByTask, [current.taskId]: item.body },
          feedbackItems: current.feedbackItems.filter((entryItem) => entryItem.id !== id),
        };
      }),
      noteDraft: state.noteDraft,
      openNote: (input: NoteInput) => setState((current) => ({
        ...current,
        noteDraft: {
          chapterId: current.chapterId,
          elementId: input.elementId,
          label: input.label,
          excerpt: input.excerpt,
          body: input.body ?? "",
          userQuestion: input.userQuestion,
          source: input.source,
        },
      })),
      updateNote: (body) => setState((current) => (
        current.noteDraft ? { ...current, noteDraft: { ...current.noteDraft, body } } : current
      )),
      cancelNote: () => setState((current) => ({ ...current, noteDraft: null })),
      submitNote: () => {
        const current = stateRef.current;
        const draft = current.noteDraft;
        const body = draft?.body.trim() ?? "";
        if (!draft || !body || current.feedbackBusy) return;
        const version = chapterEntry(findTask(current.taskId), draft.chapterId).chapter.version;
        const submissionId = createId();
        const item: FeedbackItem = {
          id: createId(),
          submissionId,
          taskId: current.taskId,
          chapterId: draft.chapterId,
          chapterVersion: version,
          body,
          userQuestion: draft.userQuestion?.trim() || undefined,
          locationLabel: draft.label.trim() || undefined,
          excerpt: draft.excerpt.trim() || undefined,
          elementId: draft.elementId,
          source: draft.source,
          status: "sending",
        };
        setState((latest) => ({
          ...latest,
          noteDraft: null,
          feedbackBusy: true,
          feedbackItems: [...latest.feedbackItems, item],
        }));
        finishFeedback(submissionId, body);
      },
      preferences: state.preferencesByTask[task.id] ?? [],
      togglePreference: (label) => setState((current) => {
        const text = label.trim();
        if (!text) return current;
        const list = current.preferencesByTask[current.taskId] ?? [];
        const next = list.includes(text) ? list.filter((item) => item !== text) : [...list, text];
        return { ...current, preferencesByTask: { ...current.preferencesByTask, [current.taskId]: next } };
      }),
      addPreference: (label) => setState((current) => {
        const text = label.trim();
        if (!text) return current;
        const list = current.preferencesByTask[current.taskId] ?? [];
        if (list.includes(text)) return current;
        return { ...current, preferencesByTask: { ...current.preferencesByTask, [current.taskId]: [...list, text] } };
      }),
      reviseProposal: (note) => setState((current) => {
        const handoff = current.handoffByTask[current.taskId];
        const text = note.trim();
        if (!handoff || handoff.phase !== "decided" || !text) return current;
        const revised = reviseProposalCopy(handoff.reason, handoff.outline, text);
        return {
          ...current,
          handoffByTask: {
            ...current.handoffByTask,
            [current.taskId]: { ...handoff, reason: revised.reason, outline: revised.outline },
          },
        };
      }),
      saveFeedbackDraft: () => {
        const current = stateRef.current;
        const body = (current.feedbackDraftByTask[current.taskId] ?? "").trim();
        if (!body) return;
        const version = chapterEntry(findTask(current.taskId), current.chapterId).chapter.version;
        const item: FeedbackItem = {
          id: createId(),
          submissionId: createId(),
          taskId: current.taskId,
          chapterId: current.chapterId,
          chapterVersion: version,
          body,
          source: "manual",
          status: "draft",
        };
        setState((latest) => ({
          ...latest,
          feedbackItems: [...latest.feedbackItems, item],
          feedbackDraftByTask: { ...latest.feedbackDraftByTask, [latest.taskId]: "" },
        }));
      },
      preview: state.preview,
      openPreview: (input) => setState((current) => ({ ...current, tab: "writer", preview: input })),
      updatePreview: (patch) => setState((current) => (
        current.preview ? { ...current, preview: { ...current.preview, ...patch } } : current
      )),
      cancelPreview: () => setState((current) => ({ ...current, preview: null })),
      confirmPreview: () => {
        const current = stateRef.current;
        const preview = current.preview;
        const body = preview?.body.trim() ?? "";
        if (!preview || !body || current.feedbackBusy) return;
        const submissionId = createId();
        const item: FeedbackItem = {
          id: createId(),
          submissionId,
          taskId: current.taskId,
          chapterId: preview.chapterId,
          chapterVersion: preview.chapterVersion,
          body,
          userQuestion: preview.userQuestion.trim(),
          locationLabel: preview.locationLabel.trim(),
          source: "companion",
          status: "sending",
        };
        setState((latest) => ({
          ...latest,
          preview: null,
          feedbackBusy: true,
          feedbackItems: [...latest.feedbackItems, item],
        }));
        finishFeedback(submissionId, body);
      },
      handoff: state.handoffByTask[task.id] ?? { phase: "idle" },
      generateNext: () => setState((current) => {
        const handoff = current.handoffByTask[current.taskId];
        if (!handoff || handoff.phase !== "decided") return current;
        return {
          ...current,
          handoffByTask: {
            ...current.handoffByTask,
            [current.taskId]: { phase: "generating", stage: STAGES[0], reason: handoff.reason },
          },
        };
      }),
      openReadyChapter: () => setState((current) => {
        const handoff = current.handoffByTask[current.taskId];
        if (!handoff || handoff.phase !== "ready") return current;
        return {
          ...current,
          chapterId: handoff.chapterId,
          chapterByTask: { ...current.chapterByTask, [current.taskId]: handoff.chapterId },
          tab: "companion",
          handoffByTask: { ...current.handoffByTask, [current.taskId]: { phase: "idle" } },
          unlocked: {
            ...current.unlocked,
            [current.taskId]: Array.from(new Set([...(current.unlocked[current.taskId] ?? []), handoff.chapterId])),
          },
        };
      }),
      chapters: task.chapters.map((item) => ({
        id: item.chapter.chapter_id,
        number: item.number,
        title: item.chapter.title,
        unlocked: unlocked.has(item.chapter.chapter_id),
      })),
      switchChapter: (chapterId) => setState((current) => {
        const currentTask = findTask(current.taskId);
        const allowed = new Set(current.unlocked[current.taskId] ?? []);
        if (!allowed.has(chapterId) || !currentTask.chapters.some((item) => item.chapter.chapter_id === chapterId)) return current;
        return {
          ...current,
          chapterId,
          chapterByTask: { ...current.chapterByTask, [current.taskId]: chapterId },
          tab: "companion",
        };
      }),
      demoFault: state.demoFault,
      setDemoFault: (fault: DemoFault) => setState((current) => ({ ...current, demoFault: fault })),
      openBook: (taskId) => setState((current) => {
        if (!allTasks().some((item) => item.id === taskId)) return current;
        const nextTask = findTask(taskId);
        const saved = current.chapterByTask[taskId];
        const allowed = new Set(current.unlocked[taskId] ?? []);
        const chapterId = saved && allowed.has(saved) ? saved : nextTask.chapters[0].chapter.chapter_id;
        return {
          ...current,
          taskId,
          chapterId,
          tab: "companion",
          chapterByTask: { ...current.chapterByTask, [taskId]: chapterId },
          unlocked: {
            ...current.unlocked,
            [taskId]: Array.from(new Set([...(current.unlocked[taskId] ?? []), chapterId])),
          },
          handoffByTask: {
            ...current.handoffByTask,
            [taskId]: current.handoffByTask[taskId] ?? { phase: "idle" },
          },
        };
      }),
      switchTask: () => setState((current) => {
        const nextId = current.taskId === "economics" ? "async" : "economics";
        const nextTask = findTask(nextId);
        const saved = current.chapterByTask[nextId];
        const allowed = new Set(current.unlocked[nextId] ?? []);
        const chapterId = saved && allowed.has(saved) ? saved : nextTask.chapters[0].chapter.chapter_id;
        return { ...current, taskId: nextId, chapterId, tab: "companion" };
      }),
      switchTaskLabel: other.switchLabel,
      roadmap: task.roadmap.map((item) => ({ ...item, current: item.id === entry.nodeId })),
      currentNodeTitle: node?.title ?? entry.chapter.title,
      chapter: entry.chapter,
      assessment: entry.assessment,
      beginHandoff: () => setState((current) => {
        const handoff = current.handoffByTask[current.taskId];
        if (handoff && handoff.phase !== "idle") return current;
        return {
          ...current,
          handoffByTask: { ...current.handoffByTask, [current.taskId]: { phase: "organizing" } },
        };
      }),
    };
  }, [state]);
}
