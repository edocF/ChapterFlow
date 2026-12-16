import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { BookOpen, RefreshCw, Square, Send } from "lucide-react";
import { AppShell, useShellControls } from "../app/AppShell";
import { ChapterRenderer } from "../chapter/ChapterRenderer";
import { LearningRuntimeProvider } from "../chapter/LearningRuntime";
import { ChapterFeedback } from "../components/interactive/ChapterFeedback";
import { SafeMarkdown } from "../components/reading/SafeMarkdown";
import { BookRecords } from "../components/reading/BookRecords";
import { AgentQuestion, AgentQuestionHistory } from "../components/reading/AgentQuestion";
import { ChapterContinuation } from "../components/reading/ChapterContinuation";
import { TodoPanel } from "../components/reading/TodoPanel";
import { ExecutionProgress } from "../components/reading/ExecutionProgress";
import { ThemeToggle } from "../components/system/ThemeToggle";
import { useBookWorkspace } from "../reading/use-book-workspace";
import { loadScroll, saveScroll } from "../reading/workspace-store";

export function BookWorkspace({ bookId, chapterId, onHome, onSelectChapter }: {
  bookId: string; chapterId?: string; onHome: () => void; onSelectChapter: (id: string) => void;
}) {
  const state = useBookWorkspace(bookId, chapterId);
  const { book, chapter, selected, execution, busy } = state;
  const [draft, setDraft] = useState("");
  const [goalEdit, setGoalEdit] = useState<{ content: string; revision: string } | null>(null);
  const [cancelActive, setCancelActive] = useState(false);
  const [savingGoal, setSavingGoal] = useState(false);
  const [showRecords, setShowRecords] = useState(false);
  const [quote, setQuote] = useState("");
  const [draftWarning, setDraftWarning] = useState(false);
  const blocked = busy || execution.pending || state.unconfirmed;

  useEffect(() => { setQuote(""); }, [selected?.chapter_id, selected?.version]);
  useEffect(() => {
    const canvas = document.querySelector<HTMLElement>(".reading-canvas");
    if (!canvas) return;
    const key = `book:${bookId}:${chapter?.chapter_id ?? "intro"}:${chapter?.version ?? 0}`;
    canvas.scrollTop = loadScroll(key);
    const save = () => saveScroll(key, canvas.scrollTop);
    canvas.addEventListener("scroll", save);
    return () => { save(); canvas.removeEventListener("scroll", save); };
  }, [bookId, chapter?.chapter_id, chapter?.version]);

  async function send() {
    const text = draft.trim();
    if (!text || blocked) return;
    if (await state.send(text, false)) setDraft("");
  }
  async function saveGoal(event: FormEvent) {
    event.preventDefault(); if (!goalEdit || savingGoal) return;
    setSavingGoal(true);
    try { if (await state.saveGoal(goalEdit.content, goalEdit.revision, cancelActive)) setGoalEdit(null); }
    finally { setSavingGoal(false); }
  }
  function selectChapter(id: string) { setQuote(""); onSelectChapter(id); }
  const syncText = state.syncing ? "正在同步学习记录…" : state.pendingEvents ? `${state.pendingEvents} 条学习记录待同步` : "作答和反馈已同步";

  if (state.loading && !book) return <div className="book-loading" role="status">正在打开书本…</div>;
  if (!book) return <div className="book-loading"><h1>暂时无法打开书本</h1><p role="alert">{state.error}</p><button className="primary-button" onClick={() => void state.refresh()}>重新读取</button><button className="text-button" onClick={onHome}>返回书架</button></div>;

  const conversationBody = (
    <>
      {state.error && <p className="book-alert" role="alert">{state.error}</p>}
      {state.before && <button className="text-button" onClick={() => void state.loadOlder()}>加载更早的对话</button>}
      <div className="book-chat-messages" aria-live="polite">
        {!state.messages.length && (
          <p className="book-chat-intro">
            {book.chapters.length
              ? "对当前章节有疑问或想调整节奏，随时告诉我。"
              : `已创建《${book.title}》。聊聊你想学什么、目前的基础或偏好的深度，聊清后我会为你整理路线并直接写出第一章。`}
          </p>
        )}
        {state.messages.map((message) => "kind" in message
          ? (message.status === "waiting" ? null : <AgentQuestionHistory key={message.message_id} message={message} />)
          : <div className={`book-message is-${message.role}`} key={message.message_id}><small>{message.role === "user" ? "你" : "Livingbook"}</small><SafeMarkdown content={message.content} /></div>)}
        {execution.pending_question && (
          <AgentQuestion
            key={`${bookId}:${execution.pending_question.request_id}`}
            bookId={bookId}
            question={execution.pending_question}
            busy={state.starting || execution.turn?.status === "running"}
            onAnswer={state.answerQuestion}
            onCancel={state.endQuestion}
          />
        )}
        {state.progress && <details className="book-progress"><summary>查看当前进度</summary><SafeMarkdown content={state.progress} /></details>}
      </div>
      {!state.connected && <p className="book-notice">连接中断，执行可能仍在继续。请核对状态。</p>}
      {execution.pending && !execution.pending_question && !busy && (
        <div className="book-notice">
          <p>上次工作尚未完成，需要明确恢复后继续。</p>
          <button className="primary-button" disabled={!execution.can_resume || state.starting} onClick={() => void state.send("", false, true)}>恢复执行</button>
        </div>
      )}
      {state.unconfirmed && (
        <div className="book-notice">
          <p>提交结果未确认，请核对对话和执行状态，避免重复发送。</p>
          <button className="text-button" onClick={() => void state.refresh()}>再次核对状态</button>
          <button className="text-button" onClick={state.acknowledgeSubmission}>我已核对，解除发送锁定</button>
        </div>
      )}
    </>
  );

  const composerBar = (
    <>
      <ExecutionProgress starting={state.starting} turn={execution.turn} events={state.events} connected={state.connected} />
      {!state.starting && <TodoPanel key={execution.turn?.turn_id ?? bookId}
        todos={(execution.turn ? execution.turn.todos : execution.todos) ?? []} />}
      <form className="book-composer" onSubmit={(event) => { event.preventDefault(); void send(); }}>
        <label className="sr-only" htmlFor="book-message">给 Livingbook 的消息</label>
        <textarea
          id="book-message"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          disabled={Boolean(execution.pending_question)}
          maxLength={64000}
          placeholder={execution.pending_question ? "请先回答上方问题…" : book.chapters.length ? "聊聊你的想法，或提出修改要求…" : "说说你想学的内容、背景或想法，聊清后我会自动为你成书…"}
          rows={3}
        />
        <div className="book-composer-actions">
          {busy
            ? <button type="button" className="text-button" disabled={state.starting || !execution.turn} onClick={() => void state.cancel()}><Square size={13} />停止执行</button>
            : <span className="book-composer-hint">方向清楚后由 Livingbook 自动成书</span>}
          <button className="primary-button" disabled={blocked || !draft.trim()}><Send size={14} />发送</button>
        </div>
      </form>
    </>
  );

  // Zero-chapter books open directly into a spacious Chat-First Studio.
  if (!book.chapters.length) {
    return (
      <div className="book-studio">
        <header className="app-header">
          <div className="header-leading">
            <div className="brand" aria-label="ChapterFlow">
              <span className="brand-mark" aria-hidden="true"><span /><span /><span /></span>
              <span>ChapterFlow</span>
            </div>
            <button type="button" className="text-button header-tool" onClick={onHome}>书架</button>
            <span className="header-separator" aria-hidden="true" />
            <span className="task-title" title={book.title}>{book.title}</span>
          </div>
          <div className="header-actions">
            <button aria-label="核对状态" className="text-button header-tool book-header-action" onClick={() => void state.refresh()}>
              <RefreshCw size={14} /><span className="book-action-label">核对状态</span>
            </button>
            <ThemeToggle />
            <button type="button" className="avatar-button" aria-label="用户菜单">F</button>
          </div>
        </header>
        <main className="book-studio-main">
          <section className="book-studio-chat" aria-label="Livingbook 对话">
            <header className="book-studio-heading">
              <span className="book-agent-mark">L</span>
              <div>
                <p className="eyebrow">构思这本书</p>
                <h1>{book.title}</h1>
              </div>
            </header>
            {book.warnings.length > 0 && <p className="book-notice">部分书稿暂时无法读取，仍可继续对话。</p>}
            {conversationBody}
          </section>
          <div className="book-studio-composer">{composerBar}</div>
        </main>
      </div>
    );
  }

  return <AppShell title={book.title} rightLabel="Livingbook" demo={false} onHome={onHome}
    actions={<><button aria-label="核对状态" className="text-button header-tool book-header-action" onClick={() => void state.refresh()}><RefreshCw size={14} /><span className="book-action-label">核对状态</span></button>
      <button aria-label="学习记录" className="text-button header-tool book-header-action" onClick={() => setShowRecords((value) => !value)}><BookOpen size={14} /><span className="book-action-label">学习记录</span></button></>}
    left={<BookNavigation>
      <p className="eyebrow">这本书</p><h2>{book.title}</h2><p className="book-muted">{book.chapters.length} 章</p>
      <section><h3>目录</h3>
        {book.chapters.map((item, index) => <button className={`book-chapter-link ${selected?.chapter_id === item.chapter_id ? "is-active" : ""}`} key={item.chapter_id} onClick={() => selectChapter(item.chapter_id)} aria-current={selected?.chapter_id === item.chapter_id ? "page" : undefined}>
          <span>{String(index + 1).padStart(2, "0")}</span><span>{item.title}<small>{item.estimated_minutes} 分钟 · 第 {item.version} 版</small></span></button>)}
      </section>
      <section>
        <details className="book-goal-panel">
          <summary>学习目标</summary>
          <div className="book-goal-markdown">
            <SafeMarkdown content={book.goal ?? "目标文件暂时不可读"} />
          </div>
          {book.goal_revision && (
            <button className="text-button" onClick={() => { setGoalEdit({ content: book.goal ?? "", revision: book.goal_revision! }); setCancelActive(false); }}>编辑目标</button>
          )}
        </details>
      </section>
    </BookNavigation>}
    main={<div className="real-book-content">
      {book.warnings.length > 0 && <p className="book-notice">部分书稿暂时无法读取。已保存的章节可继续阅读。</p>}
      {goalEdit && state.error && <div className="book-alert" role="alert">{state.error}</div>}
      {draftWarning && <p className="book-alert" role="alert">答题草稿暂时只能保留在当前页面，请勿刷新；已提交记录的同步状态见下方。</p>}
      {goalEdit && <form className="book-goal-editor goal-form" onSubmit={(event) => void saveGoal(event)}><h2>修改学习目标</h2>
        <label>新的学习目标<textarea value={goalEdit.content} onChange={(event) => setGoalEdit({ ...goalEdit, content: event.target.value })} required maxLength={64000} /></label>
        {(busy || execution.pending) && <label className="book-checkbox"><input type="checkbox" checked={cancelActive} onChange={(event) => setCancelActive(event.target.checked)} />先结束当前任务，再保存目标</label>}
        <div className="book-actions"><button className="primary-button" disabled={savingGoal || !goalEdit.content.trim()}>{savingGoal ? "正在保存…" : "保存目标"}</button><button type="button" className="text-button" onClick={() => setGoalEdit(null)}>取消编辑</button>
          <button type="button" className="text-button" onClick={() => setGoalEdit({ content: book.goal ?? "", revision: book.goal_revision! })}>重新读取目标</button></div>
      </form>}
      {showRecords && <BookRecords bookId={bookId} chapters={book.chapters} revision={state.eventRevision} />}
      {state.chapterLoading ? <p className="book-content-loading" role="status">正在读取章节…</p>
      : state.chapterError ? <div className="book-empty-chapter"><h1>章节暂时无法显示</h1><p role="alert">{state.chapterError}</p><button className="primary-button" onClick={state.reloadChapter}>重新读取章节</button></div>
      : chapter ? <div onMouseUp={() => { const selection = window.getSelection(); if (selection && !selection.isCollapsed) setQuote(selection.toString().trim().slice(0, 1600)); }}>
        {quote && <button className="text-button book-quote" onClick={() => { setDraft(`关于《${chapter.title}》（第 ${chapter.version} 版）的这段内容：\n> ${quote.replace(/\n/g, "\n> ")}\n\n`); setQuote(""); }}>引用到对话</button>}
        <ChapterRenderer key={`${bookId}:${chapter.chapter_id}:${chapter.version}`} chapter={chapter} assessment={chapter.assessment} onEvent={state.recordEvent}
          chapterNumber={book.chapters.findIndex((item) => item.chapter_id === chapter.chapter_id) + 1} draftScope={`${bookId}:${chapter.chapter_id}:v${chapter.version}`} onStorageError={() => setDraftWarning(true)} />
        {!Object.values(chapter.render_spec.elements).some((element) => element.type === "ChapterFeedback") && <LearningRuntimeProvider chapterId={chapter.chapter_id} chapterVersion={chapter.version} assessment={chapter.assessment}
          onEvent={state.recordEvent} draftScope={`${bookId}:${chapter.chapter_id}:v${chapter.version}`} onStorageError={() => setDraftWarning(true)}><ChapterFeedback interaction_id="chapter-feedback" /></LearningRuntimeProvider>}
      </div> : null}
      {chapter && selected && <ChapterContinuation key={`${bookId}:${chapter.chapter_id}:${chapter.version}`}
        bookId={bookId} chapterId={chapter.chapter_id} version={chapter.version} number={book.chapters.indexOf(selected) + 1}
        eventRevision={state.eventRevision} nextId={book.chapters[book.chapters.indexOf(selected) + 1]?.chapter_id}
        blocked={blocked} actionError={state.feedbackError} onRefresh={state.flushEvents}
        onRequest={state.useLearningFeedback} onOpen={selectChapter} />}
      <div className="book-sync" role="status">{syncText}{state.pendingEvents > 0 && <button className="text-button" disabled={state.syncing} onClick={() => void state.flushEvents()}>重试同步</button>}</div>
      {state.eventError && <p className="book-alert" role="alert">{state.eventError}<button className="text-button" onClick={() => void state.flushEvents()}>重试保存</button></p>}
    </div>}
    right={<section className="book-chat" aria-label="Livingbook 对话"><header className="book-chat-heading"><span className="book-agent-mark">L</span><div><h2>Livingbook</h2><p>一起理清想法，写成你的书</p></div></header>
      {conversationBody}
    </section>}
    composer={composerBar} />;
}

function BookNavigation({ children }: { children: ReactNode }) {
  const controls = useShellControls();
  return <nav className="book-route" aria-label="书本目录" onClick={(event) => {
    if (window.innerWidth < 768 && (event.target as HTMLElement).closest("button")) controls?.closeLeft();
  }}>{children}</nav>;
}
