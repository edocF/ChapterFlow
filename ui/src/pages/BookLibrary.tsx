import { useEffect, useRef, useState, type FormEvent } from "react";
import { Plus, ArrowRight, RefreshCw } from "lucide-react";
import { ThemeToggle } from "../components/system/ThemeToggle";
import { createBook, listBooks, type BookSummary } from "../services/book-service";
import { errorText, HttpError } from "../services/http";

export function BookLibrary({ onOpen, onDemo }: { onOpen: (id: string) => void; onDemo: () => void }) {
  const [books, setBooks] = useState<BookSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [warnings, setWarnings] = useState(false);
  const [creating, setCreating] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const [title, setTitle] = useState("");
  const alive = useRef(true), createLock = useRef(false);
  async function load(signal?: AbortSignal) {
    setLoading(true); setError("");
    try {
      const result = await listBooks(signal);
      if (alive.current && !signal?.aborted) { setBooks(result.books); setWarnings(Boolean(result.warnings.length)); setUnknown(false); }
    } catch (failure) { if (alive.current && !signal?.aborted) setError(errorText(failure)); }
    finally { if (alive.current && !signal?.aborted) setLoading(false); }
  }
  useEffect(() => {
    alive.current = true; const controller = new AbortController(); void load(controller.signal);
    return () => { alive.current = false; controller.abort(); };
  }, []);
  async function create(event: FormEvent) {
    event.preventDefault();
    if (createLock.current || !title.trim() || unknown) return;
    createLock.current = true; setCreating(true); setError("");
    try { const result = await createBook({ title: title.trim() }); if (alive.current) onOpen(result.book_id); }
    catch (failure) {
      if (alive.current) {
        if (!(failure instanceof HttpError && failure.status === 422)) { setUnknown(true); setError("建书结果尚未确认，请先刷新书架核对，避免重复创建。"); }
        else setError(errorText(failure));
      }
    } finally { createLock.current = false; if (alive.current) setCreating(false); }
  }
  return <div className="home-page real-library">
    <header className="home-header"><div className="brand"><span className="brand-mark" aria-hidden="true"><span /><span /><span /></span>ChapterFlow</div>
      <div className="header-actions"><button className="text-button" onClick={onDemo}>体验演示</button><ThemeToggle /></div></header>
    <main className="home-main">
      <div className="book-library-heading"><div><p className="eyebrow">你的学习，逐页生长</p><h1>我的交互书</h1></div>
        <button className="text-button" onClick={() => void load()} disabled={loading || creating}><RefreshCw size={14} />刷新书架</button></div>
      <p className="home-lead">给书起个名字，直接进入对话和 Livingbook 聊你的想法；聊清方向后会自动为你成书。</p>
      {error && <p className="book-alert" role="alert">{error}</p>}
      {warnings && <p className="book-notice">部分书稿暂时无法读取，已保存的书本仍可打开。</p>}
      {loading && <p role="status">正在读取书架…</p>}
      {!loading && !books.length && !error && <div className="book-library-empty"><span className="book-empty-mark">01</span><h2>给好奇心留一本书</h2><p>只需要起个书名，就可以直接和 Livingbook 对话并成书。</p><button className="primary-button" onClick={() => setShowForm(true)}>创建第一本书 <ArrowRight size={15} /></button></div>}
      {books.length > 0 && <div className="bookshelf"><section className="shelf"><div className="shelf-row">
        {books.map((item, index) => <button key={item.book_id} className="book-cover" onClick={() => onOpen(item.book_id)} aria-label={item.title}>
          <span className={`cover-band tone-${["sand", "ink", "moss", "clay"][index % 4]}`} /><span className="cover-title">{item.title}</span><span className="cover-meta">{item.chapters.length ? `${item.chapters.length} 章` : "等待第一章"}</span></button>)}
        <button className="book-cover is-new" onClick={() => setShowForm(true)}><Plus size={18} /><span>加一本</span></button>
      </div><div className="shelf-plank" aria-hidden="true" /></section></div>}
      {showForm && <section className="book-create-card" aria-labelledby="create-book-title"><div className="book-section-heading"><h2 id="create-book-title">开始一本新书</h2><button className="text-button" disabled={creating} onClick={() => setShowForm(false)}>收起</button></div>
        <form onSubmit={(event) => void create(event)} className="goal-form">
          <label>书名<input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={200} required autoFocus placeholder="例如：理解 Python 异步 / 主动型 Agent 设计" /></label>
          <p className="book-muted">创建后会直接进入对话窗口，在交流中逐步确定目标并由 Livingbook 自动成书。</p>
          <button className="primary-button" disabled={creating || unknown || !title.trim()}>{creating ? "正在创建…" : "创建并开始对话"}<ArrowRight size={15} /></button>
        </form></section>}
    </main>
  </div>;
}
