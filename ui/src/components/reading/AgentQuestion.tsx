import { useState, type FormEvent } from "react";
import type { PendingQuestion, QuestionMessage, UserAnswers } from "../../services/user-input";

type Draft = Record<string, { selected: string; text: string }>;
const key = (bookId: string, requestId: string) => `chapterflow.question.${bookId}.${requestId}`;

export function AgentQuestion({ bookId, question, busy, onAnswer, onCancel }: {
  bookId: string; question: PendingQuestion; busy: boolean;
  onAnswer: (answers: UserAnswers) => Promise<boolean>; onCancel: () => Promise<void>;
}) {
  const [storageError, setStorageError] = useState(false);
  const [draft, setDraft] = useState<Draft>(() => {
    const initial = Object.fromEntries(question.questions.map((q) => [q.id, { selected: q.options.length ? "0" : "other", text: "" }]));
    try {
      const value = JSON.parse(localStorage.getItem(key(bookId, question.request_id)) ?? "null") as unknown;
      if (value && typeof value === "object") for (const q of question.questions) {
        const row = (value as Draft)[q.id];
        if (row && typeof row.text === "string" && row.text.length <= 4000 &&
          (row.selected === "other" || q.options[Number(row.selected)])) initial[q.id] = row;
      }
    } catch { /* A blocked/corrupt store must not prevent answering. */ }
    return initial;
  });
  const [submitting, setSubmitting] = useState(false);
  const locked = busy || submitting;
  const answers: UserAnswers = Object.fromEntries(question.questions.map((q) => [q.id, {
    answers: [draft[q.id].selected === "other" ? draft[q.id].text : q.options[Number(draft[q.id].selected)].label],
  }]));
  const complete = Object.values(answers).every((row) => row.answers[0].trim());
  function change(id: string, update: Partial<Draft[string]>) {
    const value = { ...draft, [id]: { ...draft[id], ...update } };
    setDraft(value);
    try { localStorage.setItem(key(bookId, question.request_id), JSON.stringify(value)); setStorageError(false); }
    catch { setStorageError(true); }
  }
  async function submit(event: FormEvent) {
    event.preventDefault(); if (locked || !complete) return;
    setSubmitting(true);
    try {
      if (await onAnswer(answers)) try { localStorage.removeItem(key(bookId, question.request_id)); } catch { /* Saved on server. */ }
    } finally { setSubmitting(false); }
  }
  return <form className="agent-question" onSubmit={(event) => void submit(event)} aria-label="Livingbook 提问">
    <div className="agent-question-heading"><span>需要你的决定</span><small>{question.questions.length} 个问题</small></div>
    {question.questions.map((q, index) => <fieldset key={q.id} disabled={locked}>
      <legend><small>{question.questions.length > 1 ? `${index + 1}. ` : ""}{q.header}</small><strong>{q.question}</strong></legend>
      {q.options.map((option, optionIndex) => <label className={`agent-question-option ${draft[q.id].selected === String(optionIndex) ? "is-selected" : ""}`} key={option.label}>
        <input type="radio" name={`${question.request_id}:${q.id}`} checked={draft[q.id].selected === String(optionIndex)} onChange={() => change(q.id, { selected: String(optionIndex) })} />
        <span><strong>{option.label}</strong><small>{option.description}</small></span>
      </label>)}
      {q.options.length > 0 && <label className="agent-question-other"><input type="radio" name={`${question.request_id}:${q.id}`} checked={draft[q.id].selected === "other"} onChange={() => change(q.id, { selected: "other" })} />自己填写</label>}
      {draft[q.id].selected === "other" && <textarea aria-label={q.header} maxLength={4000} rows={3} value={draft[q.id].text} placeholder="写下你的想法…" onChange={(event) => change(q.id, { text: event.target.value })} />}
    </fieldset>)}
    {storageError && <p className="book-alert" role="alert">回答草稿暂时只能保留在当前页面，请勿刷新。</p>}
    <p className="agent-question-hint">确认提交后，Livingbook 会沿用当前工作继续。</p>
    <div className="agent-question-actions"><button className="primary-button" disabled={locked || !complete}>{submitting ? "正在保存…" : "提交并继续"}</button>
      <button type="button" className="text-button" disabled={locked} onClick={() => void onCancel()}>结束本次任务</button></div>
  </form>;
}

export function AgentQuestionHistory({ message }: { message: QuestionMessage }) {
  return <section className="agent-question is-history"><div className="agent-question-heading"><span>Livingbook 提问</span><small>{message.status === "answered" ? "已回答" : "已结束"}</small></div>
    {message.questions.map((q) => <div className="agent-question-answer" key={q.id}><strong>{q.question}</strong>
      {message.answers?.[q.id] && <p>{message.answers[q.id].answers[0]}</p>}</div>)}
  </section>;
}
