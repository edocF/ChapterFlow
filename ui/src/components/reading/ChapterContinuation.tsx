import { useEffect, useState } from "react";
import { getLearningFeedback, type LearningFeedback } from "../../services/book-service";
import { errorText } from "../../services/http";

const difficulty = { too_easy: "太简单", just_right: "难度合适", too_hard: "太难", unknown: "未识别的难度" };
const evaluation = { correct: "正确", incorrect: "有误", invalid: "格式无效", ungraded: "未自动评分" };

export function ChapterContinuation({ bookId, chapterId, version, number, eventRevision, nextId, blocked, actionError, onRefresh, onRequest, onOpen }: {
  bookId: string; chapterId: string; version: number; number: number; eventRevision: number; nextId?: string; blocked: boolean; actionError: string;
  onRefresh: () => Promise<boolean>; onRequest: (append: boolean) => Promise<boolean>; onOpen: (id: string) => void;
}) {
  const [view, setView] = useState<LearningFeedback | null>(null);
  const [loadError, setLoadError] = useState("");
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoadError("");
    void getLearningFeedback(bookId, chapterId, version, controller.signal)
      .then((value) => { if (!controller.signal.aborted) setView(value); })
      .catch((error) => { if (!controller.signal.aborted) setLoadError(errorText(error)); });
    return () => controller.abort();
  }, [bookId, chapterId, version, eventRevision, revision]);

  async function refresh() {
    await onRefresh();
    setRevision((value) => value + 1);
  }

  return <section className="chapter-continuation" aria-label="本章学习记录">
    <div className="book-section-heading"><h3>本章学习记录</h3>
      <button type="button" className="text-button" onClick={() => void refresh()}>更新记录</button></div>
    {loadError ? <p className="book-alert" role="alert">{loadError}</p> : view ? <>
      <p>参考第 {number} 章第 {version} 版的 {view.event_count} 条已同步记录。</p>
      {!view.coverage.omitted_submissions && !view.observations.some((row) => row.submission_count > 0) && <p>暂无已提交作答。继续时将参考已有对话、学习目标和已提交的反馈。</p>}
      {(view.observations.length > 0 || view.feedback.length > 0) && <details><summary>查看本次参考的作答和反馈</summary>
        {view.observations.map((row) => <div className="book-record" key={row.interaction_id}>
          <strong>{row.question}</strong>
          <p>提交 {row.submission_count} 次 · 提示 {row.hint_count} 次 · 重试 {row.retry_count} 次</p>
          <ul>{row.submissions.map((answer) => <li key={answer.seq}>第 {answer.attempt} 次 · {evaluation[answer.evaluation]}<p>{formatAnswer(answer.answer, row.choices)}</p></li>)}</ul>
        </div>)}
        {view.feedback.map((row) => <div className="book-record" key={row.seq}><strong>{difficulty[row.difficulty]}</strong>{row.comment && <p>{row.comment}</p>}</div>)}
      </details>}
      {view.coverage.truncated && <p className="book-muted">已省略 {view.coverage.omitted_interactions} 道题、{view.coverage.omitted_submissions} 次提交及 {view.coverage.omitted_feedback} 条反馈。{view.coverage.text_truncated && "部分文字也已截断。"}</p>}
      {view.invalid_event_count > 0 && <p className="book-muted">{view.invalid_event_count} 条记录格式无效。</p>}
    </> : <p role="status">正在读取已同步记录…</p>}
    {actionError && <p className="book-alert" role="alert">{actionError}</p>}
    <div className="book-actions">
      <button type="button" className="text-button" disabled={blocked || !view || !!loadError} onClick={() => void onRequest(false)}>整理本章反馈</button>
      {nextId ? <button type="button" className="primary-button" onClick={() => onOpen(nextId)}>打开已保存的第 {number + 1} 章</button>
        : <button type="button" className="primary-button" disabled={blocked || !view?.is_current_version || !!loadError} onClick={() => void onRequest(true)}>结合反馈生成下一章</button>}
    </div>
    {!nextId && <p className="book-muted">按已保存的正式版本保留已有章节，只新增一章。</p>}
  </section>;
}

function formatAnswer(answer: Record<string, unknown>, choices: LearningFeedback["observations"][number]["choices"]): string {
  const label = (id: string, items?: { id: string; label: string }[]) => items?.find((item) => item.id === id)?.label ?? id;
  if (typeof answer.answer === "string") return answer.answer;
  if (Array.isArray(answer.selected) && answer.selected.every((value) => typeof value === "string")) return answer.selected.map((id) => label(id, choices?.options)).join("、");
  if (Array.isArray(answer.order) && answer.order.every((value) => typeof value === "string")) return answer.order.map((id) => label(id, choices?.items)).join(" → ");
  if (answer.pairs && typeof answer.pairs === "object" && !Array.isArray(answer.pairs)) {
    const entries = Object.entries(answer.pairs);
    const labels = entries.flatMap(([left, right]) => typeof right === "string" ? [`${label(left, choices?.left)} → ${label(right, choices?.right)}`] : []);
    if (labels.length === entries.length) return labels.join("、");
  }
  return "无可读答案";
}
