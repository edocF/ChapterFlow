import { useEffect, useState } from "react";
import { getEvents, type BookSummary, type SavedEvent } from "../../services/book-service";
import { errorText } from "../../services/http";

const labels: Record<string, string> = { answer_submitted: "作答", hint_opened: "查看提示", retry_started: "再次练习",
  confidence_submitted: "信心反馈", chapter_feedback_submitted: "章节反馈", chapter_completed: "完成章节" };
function description(event: SavedEvent) {
  const payload = event.payload;
  const values = [typeof payload.comment === "string" ? payload.comment : "", typeof payload.text === "string" ? payload.text : "",
    typeof payload.difficulty === "string" ? ({ too_easy: "太简单", just_right: "难度合适", too_hard: "太难" }[payload.difficulty] ?? payload.difficulty) : ""];
  return values.filter(Boolean).join(" · ") || "这条学习记录已保存到书库。";
}
export function BookRecords({ bookId, chapters, revision }: { bookId: string; chapters: BookSummary["chapters"]; revision: number }) {
  const [rows, setRows] = useState<SavedEvent[]>([]);
  const [after, setAfter] = useState(0);
  const [more, setMore] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    setRows([]); setAfter(0); setLoading(true); setError("");
    void getEvents(bookId, { limit: 20 }, controller.signal).then((page) => {
      if (!controller.signal.aborted) { setRows(page.events); setAfter(page.next_after); setMore(page.events.length === 20); }
    }).catch((failure) => { if (!controller.signal.aborted) setError(errorText(failure)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [bookId, revision]);
  async function loadMore() {
    setLoading(true);
    try { const page = await getEvents(bookId, { after, limit: 20 }); setRows((current) => [...current, ...page.events]); setAfter(page.next_after); setMore(page.events.length === 20); }
    catch (failure) { setError(errorText(failure)); } finally { setLoading(false); }
  }
  return <section className="book-records" aria-label="已保存的学习记录"><h3>已保存的学习记录</h3>
    {error && <p role="alert">{error}</p>}
    {!loading && !rows.length && !error && <p className="book-muted">还没有保存的作答或反馈。</p>}
    {rows.map((event) => <div className="book-record" key={event.event_id}>
      <strong>{labels[event.type] ?? "学习记录"}</strong><small>{chapters.find((item) => item.chapter_id === event.chapter_id)?.title ?? "历史章节"} · 第 {event.chapter_version} 版</small><p>{description(event)}</p>
    </div>)}
    {loading && <p role="status">正在读取记录…</p>}
    {more && <button className="text-button" disabled={loading} onClick={() => void loadMore()}>加载更多记录</button>}
  </section>;
}
