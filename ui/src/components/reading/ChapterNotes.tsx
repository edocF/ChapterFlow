import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { locateInChapter } from "../../reading/locate";
import { useReadingSession } from "../../reading/ReadingSession";
import type { FeedbackItem, NoteDraft } from "../../reading/types";

function escapeId(value: string) {
  if (typeof CSS !== "undefined" && typeof CSS.escape === "function") return CSS.escape(value);
  return value.replace(/([^a-zA-Z0-9_-])/g, "\\$1");
}

function statusText(item: FeedbackItem) {
  if (item.pendingRetry || item.status === "failed") return "发送失败，可重试";
  if (item.status === "sending") return "发送中";
  if (item.status === "draft") return "草稿";
  if (item.status === "used" && item.usedInChapter) return `已用于第 ${item.usedInChapter} 章`;
  if (item.status === "recorded") return "已记录";
  return "";
}

function NoteCard({ item }: { item: FeedbackItem }) {
  const session = useReadingSession();
  const label = statusText(item);
  return (
    <aside className="margin-note" aria-label="给作者的留言">
      <p className="eyebrow">给作者的留言</p>
      {item.excerpt && <blockquote>{item.excerpt}</blockquote>}
      <p>{item.body}</p>
      {label && <p className="message-status">{label}</p>}
      <div className="message-actions">
        {item.status !== "sending" && (
          <button type="button" onClick={() => session.deleteFeedback(item.id)}>删除</button>
        )}
        {(item.status === "failed" || item.pendingRetry) && (
          <button type="button" disabled={session.feedbackBusy} onClick={() => session.retryFeedback(item.id)}>重试</button>
        )}
      </div>
    </aside>
  );
}

function NoteComposer({ draft }: { draft: NoteDraft }) {
  const session = useReadingSession();

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      session.cancelNote();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [session]);

  return (
    <form
      className="author-note"
      aria-label="给作者留言"
      onSubmit={(event) => {
        event.preventDefault();
        session.submitNote();
      }}
    >
      <p className="eyebrow">给作者留言</p>
      <p className="author-note-place">{draft.label}</p>
      {draft.excerpt && <blockquote>{draft.excerpt}</blockquote>}
      {draft.userQuestion && <p className="author-note-question">相关问题：{draft.userQuestion}</p>}
      <label>
        想让作者记住的
        <textarea
          value={draft.body}
          placeholder="例如：这里再给一个代码例子"
          onChange={(event) => session.updateNote(event.target.value)}
          autoFocus
        />
      </label>
      <div className="reference-card-actions">
        <button type="button" onClick={session.cancelNote}>取消</button>
        <button type="submit" className="primary-button" disabled={session.feedbackBusy || !draft.body.trim()}>
          {session.feedbackBusy ? "留下中" : "留下"}
        </button>
      </div>
    </form>
  );
}

export function ChapterNotes() {
  const session = useReadingSession();
  const draft = session.noteDraft?.chapterId === session.chapterId ? session.noteDraft : null;
  const notes = session.feedbackItems.filter((item) => item.chapterId === session.chapterId);
  const draftRef = useRef(draft);
  const notesRef = useRef(notes);
  draftRef.current = draft;
  notesRef.current = notes;
  const signature = `${draft?.elementId ?? ""}|${notes.map((item) => `${item.id}:${item.elementId ?? ""}:${item.status}`).join(",")}`;
  const [hosts, setHosts] = useState<Record<string, HTMLElement>>({});
  const [readyChapter, setReadyChapter] = useState<string | null>(null);

  useLayoutEffect(() => {
    const root = document.querySelector(".chapter-document");
    const next: Record<string, HTMLElement> = {};
    const take = (key: string, elementId?: string) => {
      if (!elementId || !(root instanceof HTMLElement)) return;
      const element = root.querySelector(`#${escapeId(elementId)}`);
      if (element instanceof HTMLElement) next[key] = element;
    };
    const currentDraft = draftRef.current;
    if (currentDraft?.elementId) take("draft", currentDraft.elementId);
    for (const note of notesRef.current) take(note.id, note.elementId);
    setHosts(next);
    setReadyChapter(session.chapterId);
  }, [signature, session.chapterId]);

  const place = draft ? `${draft.chapterId}\n${draft.elementId ?? ""}\n${draft.excerpt}` : "";
  useEffect(() => {
    const current = draftRef.current;
    if (!current) return;
    const found = locateInChapter(current.elementId, current.excerpt);
    if (!found) document.querySelector(".author-note")?.scrollIntoView({ block: "center" });
  }, [place]);

  const settled = readyChapter === session.chapterId;
  const draftNode = draft && settled ? <NoteComposer draft={draft} /> : null;
  const draftHost = hosts.draft;

  return (
    <>
      {settled && draft && !draftHost && <div className="loose-note">{draftNode}</div>}
      {settled && draft && draftHost && createPortal(draftNode, draftHost)}
      {settled && notes.map((note) => {
        const host = note.elementId ? hosts[note.id] : undefined;
        const card = <NoteCard item={note} />;
        return host ? createPortal(card, host, note.id) : <div key={note.id} className="loose-note">{card}</div>;
      })}
    </>
  );
}
