import { useEffect, useRef, useState } from "react";
import type { ChapterPackage } from "../chapter/package-schema";
import type { LearningEventDraft } from "../chapter/LearningRuntime";
import { createLearningEvent, isChapterLearningEventType, isInteractionLearningEventType, type LearningEvent } from "../events/learning-events";
import { createBookEventQueue } from "../events/book-event-queue";
import * as books from "../services/book-service";
import { errorText, ProtocolError } from "../services/http";
import { watchTurn, type Turn, type TurnEvent } from "../services/turn-client";
import { cancelUserQuestion, saveUserAnswer, type UserAnswers } from "../services/user-input";

function mergeMessages(items: books.BookMessage[]) {
  const merged = new Map<string, books.BookMessage>();
  for (const item of items) merged.set(item.message_id, item);
  return [...merged.values()];
}

/** One mounted book owns its requests/subscription. Cleanup never stops server work. */
export function useBookWorkspace(bookId: string, requestedChapter?: string) {
  const [book, setBook] = useState<books.Book | null>(null);
  const [messages, setMessages] = useState<books.BookMessage[]>([]);
  const [before, setBefore] = useState<string | null>(null);
  const [execution, setExecution] = useState<books.Execution>({ turn: null, pending: false, can_resume: false });
  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const [progress, setProgress] = useState("");
  const [events, setEvents] = useState<TurnEvent[]>([]);
  const [connected, setConnected] = useState(true);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const [chapter, setChapter] = useState<ChapterPackage | null>(null);
  const [chapterError, setChapterError] = useState("");
  const [chapterLoading, setChapterLoading] = useState(false);
  const [chapterAttempt, setChapterAttempt] = useState(0);
  const [pendingEvents, setPendingEvents] = useState(0);
  const [eventError, setEventError] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [eventRevision, setEventRevision] = useState(0);
  const [feedbackError, setFeedbackError] = useState("");
  const epoch = useRef(0);
  const lifetime = useRef<AbortController | null>(null);
  const watcher = useRef<(() => void) | null>(null);
  const watchedId = useRef("");
  const initializedMessages = useRef(false);
  const recoverySequence = useRef(0);
  const startLock = useRef(false);
  const queue = useRef(createBookEventQueue());
  const unsaved = useRef<LearningEvent[]>([]);
  const selected = book?.chapters.find((item) => item.chapter_id === requestedChapter) ?? book?.chapters[0];

  function observe(turn: Turn) {
    if (turn.status !== "running" || watchedId.current === turn.turn_id) return;
    watcher.current?.(); watchedId.current = turn.turn_id;
    const token = epoch.current;
    setProgress("");
    setEvents([]);
    watcher.current = watchTurn(turn.turn_id, {
      event: (event) => {
        if (epoch.current !== token || watchedId.current !== turn.turn_id) return;
        setEvents((items) => [...items, event].slice(-256));
        if (event.kind === "todo/write" && event.todos) {
          setExecution((value) => value.turn?.turn_id === turn.turn_id
            ? { ...value, turn: { ...value.turn, todos: event.todos } } : value);
        }
        if (event.kind === "book_saved") void refresh();
      },
      progress: (part) => { if (epoch.current === token) setProgress((text) => text + part); },
      connection: (value) => { if (epoch.current === token) setConnected(value); },
      question: () => { if (epoch.current === token) void refresh(); },
      finish: (finished) => {
        if (epoch.current !== token) return;
        watchedId.current = ""; setProgress(""); setConnected(true);
        setExecution((value) => ({ ...value, turn: finished }));
        if (finished.status === "failed") setError("这次执行未完成，请核对状态后继续。");
        void refresh();
      },
      lost: () => { if (epoch.current === token) { watchedId.current = ""; setConnected(false); void refresh(); } },
    }, lifetime.current?.signal);
  }

  async function refresh() {
    const token = epoch.current;
    const requestNumber = ++recoverySequence.current;
    try {
      const restored = await books.recoverBook(bookId, lifetime.current?.signal);
      if (epoch.current !== token || requestNumber !== recoverySequence.current) return;
      setBook(restored.book);
      setMessages((current) => mergeMessages([...current, ...restored.messages.messages]));
      if (!initializedMessages.current) { setBefore(restored.messages.next_before); initializedMessages.current = true; }
      setExecution(restored.execution); setUnconfirmed(restored.unconfirmed);
      if (restored.execution.turn) observe(restored.execution.turn);
      else { watcher.current?.(); watchedId.current = ""; }
    } catch (failure) {
      if (epoch.current === token && requestNumber === recoverySequence.current && !lifetime.current?.signal.aborted) setError(errorText(failure));
    } finally { if (epoch.current === token && requestNumber === recoverySequence.current) setLoading(false); }
  }

  async function flushEvents(): Promise<boolean> {
    const token = epoch.current;
    setSyncing(true); setEventError("");
    try {
      while (unsaved.current.length) { queue.current.enqueue(bookId, [unsaved.current[0]]); unsaved.current.shift(); }
      setPendingEvents(queue.current.list(bookId).reduce((sum, row) => sum + row.batch.events.length, 0));
      const hadPending = queue.current.list(bookId).length > 0;
      await queue.current.flush(bookId);
      if (epoch.current === token && hadPending) setEventRevision((value) => value + 1);
      return !unsaved.current.length && !queue.current.list(bookId).length;
    } catch {
      if (epoch.current === token) setEventError(unsaved.current.length ? "学习记录尚未保存到本地，请保留页面并重试。" : "学习记录已保留在本地，尚未同步到书库。可稍后重试。");
      return false;
    } finally {
      if (epoch.current === token) {
        try { setPendingEvents(unsaved.current.length + queue.current.list(bookId).reduce((sum, row) => sum + row.batch.events.length, 0)); }
        catch { setEventError("无法读取本地待同步记录，请保留页面并重试。"); }
        setSyncing(false);
      }
    }
  }

  useEffect(() => {
    epoch.current++; lifetime.current = new AbortController(); initializedMessages.current = false;
    setBook(null); setMessages([]); setBefore(null); setLoading(true); setError(""); setFeedbackError("");
    setChapter(null); setProgress(""); setEvents([]); setStarting(false); startLock.current = false;
    void refresh(); void flushEvents();
    return () => { epoch.current++; lifetime.current?.abort(); watcher.current?.(); watchedId.current = ""; };
    // A book's lifetime intentionally owns its initial recovery and callbacks.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bookId]);

  useEffect(() => {
    const controller = new AbortController();
    setChapter(null); setChapterError("");
    if (!selected) { setChapterLoading(false); return () => controller.abort(); }
    setChapterLoading(true);
    void books.getChapter(bookId, selected.chapter_id, selected.version, controller.signal).then((value) => {
      if (!controller.signal.aborted) setChapter(value);
    }).catch((failure) => { if (!controller.signal.aborted) setChapterError(errorText(failure)); })
      .finally(() => { if (!controller.signal.aborted) setChapterLoading(false); });
    return () => controller.abort();
  }, [bookId, selected?.chapter_id, selected?.version, chapterAttempt]);

  async function send(message: string, generate = false, resume = false): Promise<boolean> {
    return startExecution(async () => {
      if (resume) books.clearUnconfirmedSubmission(bookId);
      return resume ? books.resumeBookTurn(bookId) : books.startBookTurn(bookId,
        generate ? { message, required_output: "book" } : { message });
    });
  }

  async function startExecution(start: (token: number) => Promise<Turn | null>, reportError = setError): Promise<boolean> {
    if (startLock.current) return false;
    startLock.current = true; setStarting(true); setError(""); setEvents([]); setProgress("");
    const token = epoch.current;
    try {
      const turn = await start(token);
      if (epoch.current !== token || !turn) return false;
      setExecution({ turn, pending: false, can_resume: false }); setUnconfirmed(false);
      observe(turn); void refresh(); return true;
    } catch (failure) {
      if (epoch.current === token) { reportError(errorText(failure)); setUnconfirmed(books.hasUnconfirmedSubmission(bookId)); void refresh(); }
      return false;
    } finally { if (epoch.current === token) { startLock.current = false; setStarting(false); } }
  }

  async function useLearningFeedback(append: boolean) {
    if (!book || !selected || execution.pending || execution.turn?.status === "running" || unconfirmed) return false;
    const { chapter_id, version } = selected;
    if (append && book.chapters.at(-1)?.chapter_id !== chapter_id) return false;
    setFeedbackError("");
    return startExecution(async (token) => {
      const synced = await flushEvents();
      if (epoch.current !== token) return null;
      if (!synced) throw new ProtocolError("feedback_unsynced");
      const view = await books.getLearningFeedback(bookId, chapter_id, version, lifetime.current?.signal);
      if (epoch.current !== token) return null;
      if (append && (!view.is_current_version || view.book_revision !== book.book_revision)) throw new ProtocolError("feedback_source_changed");
      if (unsaved.current.length || queue.current.list(bookId).length) throw new ProtocolError("feedback_unsynced");
      return books.startBookTurn(bookId, {
        message: append ? "请结合本章作答和反馈，保留已有章节，只新增下一章。先简述你准备怎样调整。"
          : "请整理本章的作答和反馈，说明你的判断与建议，可以更新 Note 和路线。暂不新增或重写章节。",
        learning_feedback: { chapter_id, chapter_version: version, through_seq: view.through_seq },
        ...(append ? { required_output: "book", chapter_action: "append_one", expected_book_revision: view.book_revision } as const : {}),
      });
    }, setFeedbackError);
  }

  async function cancel() {
    const turn = execution.turn;
    if (!turn) return;
    const token = epoch.current;
    try { await books.cancelBookTurn(bookId, turn.turn_id); if (epoch.current === token) { watcher.current?.(); watchedId.current = ""; setProgress(""); await refresh(); } }
    catch (failure) { if (epoch.current === token) { setError(errorText(failure)); void refresh(); } }
  }
  async function answerQuestion(answers: UserAnswers): Promise<boolean> {
    const question = execution.pending_question;
    if (!question || startLock.current) return false;
    const token = epoch.current;
    startLock.current = true; setStarting(true); setError("");
    let saved = false;
    try {
      const receipt = await saveUserAnswer(bookId, question.request_id, answers);
      saved = true;
      if (epoch.current !== token) return true;
      const next = await books.getExecution(bookId, lifetime.current?.signal);
      if (epoch.current !== token) return true;
      setExecution(next);
      // Only this first explicit submission can chain continuation. Refresh/replay
      // never starts a model; an ambiguous Turn submission also keeps its lock.
      if (!receipt.replayed && next.can_resume && !books.hasUnconfirmedSubmission(bookId)) {
        const turn = await books.resumeBookTurn(bookId, question.request_id);
        if (epoch.current !== token) return true;
        setExecution({ turn, pending: false, can_resume: false }); observe(turn);
      }
      await refresh();
      return true;
    } catch (failure) {
      if (epoch.current === token) {
        setError(saved ? `回答已保存，继续执行尚未确认。${errorText(failure)}` : errorText(failure));
        try { setUnconfirmed(books.hasUnconfirmedSubmission(bookId)); } catch { /* Existing recovery reports storage errors. */ }
        void refresh();
      }
      return saved;
    } finally { if (epoch.current === token) { startLock.current = false; setStarting(false); } }
  }
  async function endQuestion() {
    const question = execution.pending_question;
    if (!question || startLock.current) return;
    const token = epoch.current;
    startLock.current = true; setStarting(true); setError("");
    try { await cancelUserQuestion(bookId, question.request_id); if (epoch.current === token) await refresh(); }
    catch (failure) { if (epoch.current === token) { setError(errorText(failure)); void refresh(); } }
    finally { if (epoch.current === token) { startLock.current = false; setStarting(false); } }
  }
  async function loadOlder() {
    if (!before) return;
    const token = epoch.current;
    try {
      const page = await books.getMessages(bookId, { before_message_id: before }, lifetime.current?.signal);
      if (epoch.current === token) { setMessages((current) => mergeMessages([...page.messages, ...current])); setBefore(page.next_before); }
    } catch (failure) { if (epoch.current === token) setError(errorText(failure)); }
  }
  async function saveGoal(content: string, revision: string, cancelActive: boolean) {
    const token = epoch.current;
    try {
      await books.updateGoal(bookId, { content, expected_revision: revision, cancel_active: cancelActive });
      if (epoch.current !== token) return false;
      setError(""); await refresh(); return true;
    } catch (failure) { if (epoch.current === token) { setError(errorText(failure)); void refresh(); } return false; }
  }
  function recordEvent(draft: LearningEventDraft) {
    let event: LearningEvent;
    if (isInteractionLearningEventType(draft.type)) event = createLearningEvent({ type: draft.type, chapterId: draft.chapter_id,
      chapterVersion: draft.chapter_version, interactionId: draft.interaction_id, attempt: draft.attempt, payload: draft.payload });
    else if (isChapterLearningEventType(draft.type)) event = createLearningEvent({ type: draft.type, chapterId: draft.chapter_id, chapterVersion: draft.chapter_version, payload: draft.payload });
    else return;
    unsaved.current.push(event); void flushEvents();
  }

  return { book, messages, before, execution, loading, starting, error, setError, progress, events, connected, unconfirmed,
    chapter, chapterError, chapterLoading, selected, pendingEvents, eventError, syncing, eventRevision,
    busy: starting || execution.turn?.status === "running", refresh, send, cancel, answerQuestion, endQuestion, loadOlder, saveGoal, recordEvent, flushEvents,
    useLearningFeedback, feedbackError,
    reloadChapter: () => setChapterAttempt((value) => value + 1),
    acknowledgeSubmission: () => { books.clearUnconfirmedSubmission(bookId); setUnconfirmed(false); } };
}
