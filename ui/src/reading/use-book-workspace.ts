import { useEffect, useRef, useState } from "react";
import type { ChapterPackage } from "../chapter/package-schema";
import * as books from "../services/book-service";
import { errorText } from "../services/http";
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
  const epoch = useRef(0);
  const lifetime = useRef<AbortController | null>(null);
  const watcher = useRef<(() => void) | null>(null);
  const watchedId = useRef("");
  const initializedMessages = useRef(false);
  const recoverySequence = useRef(0);
  const startLock = useRef(false);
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

  useEffect(() => {
    epoch.current++; lifetime.current = new AbortController(); initializedMessages.current = false;
    setBook(null); setMessages([]); setBefore(null); setLoading(true); setError("");
    setChapter(null); setProgress(""); setEvents([]); setStarting(false); startLock.current = false;
    void refresh();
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
        generate ? {
          message, required_output: "book",
          ...(book?.chapters.length ? { chapter_action: "append_one", expected_book_revision: book.book_revision } as const : {}),
        } : { message });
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
  return { book, messages, before, execution, loading, starting, error, setError, progress, events, connected, unconfirmed,
    chapter, chapterError, chapterLoading, selected,
    busy: starting || execution.turn?.status === "running", refresh, send, cancel, answerQuestion, endQuestion, loadOlder, saveGoal,
    reloadChapter: () => setChapterAttempt((value) => value + 1),
    acknowledgeSubmission: () => { books.clearUnconfirmedSubmission(bookId); setUnconfirmed(false); } };
}
