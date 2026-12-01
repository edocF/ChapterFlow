import { ArrowLeft, ArrowUpRight } from "lucide-react";
import { useState, type FormEvent } from "react";
import { ThemeToggle } from "../components/system/ThemeToggle";
import { findTask } from "../reading/library";

const PREFERENCE_CHOICES = ["多用代码例子", "少用比喻", "每章短一点", "先讲能做什么"];

export function ContentsPage({
  taskId,
  unlockedIds,
  preferences,
  onTogglePreference,
  onAddPreference,
  onBack,
  onOpen,
}: {
  taskId: string;
  unlockedIds: string[];
  preferences: string[];
  onTogglePreference: (label: string) => void;
  onAddPreference: (label: string) => void;
  onBack: () => void;
  onOpen: (chapterId: string) => void;
}) {
  const book = findTask(taskId);
  const open = new Set(unlockedIds);
  const minutes = book.chapters.reduce((sum, item) => sum + item.chapter.estimated_minutes, 0);
  const [custom, setCustom] = useState("");
  const chips = [...PREFERENCE_CHOICES, ...preferences.filter((item) => !PREFERENCE_CHOICES.includes(item))];
  const addCustom = (event: FormEvent) => {
    event.preventDefault();
    const text = custom.trim();
    if (!text) return;
    onAddPreference(text);
    setCustom("");
  };

  return (
    <div className="contents-page">
      <header className="home-header">
        <button type="button" className="text-button header-tool" onClick={onBack}>
          <ArrowLeft size={16} aria-hidden="true" />
          书架
        </button>
        <div className="header-actions">
          <span className="demo-badge">演示模式</span>
          <ThemeToggle />
        </div>
      </header>
      <main className="contents-main">
        <p className="eyebrow">目录</p>
        <h1>{book.title}</h1>
        <p className="contents-lead">
          {book.chapters.length} 章 · 约 {minutes} 分钟
        </p>
        <section className="author-prefs" aria-label="写给作者的长期偏好">
          <h2>写给作者的长期偏好</h2>
          <p>这些偏好对整本书生效。下一章方案会带上它们，不用每章再说一遍。</p>
          <div className="pref-chips">
            {chips.map((item) => (
              <button
                key={item}
                type="button"
                aria-pressed={preferences.includes(item)}
                onClick={() => onTogglePreference(item)}
              >
                {item}
              </button>
            ))}
          </div>
          <form className="pref-add" onSubmit={addCustom}>
            <input
              value={custom}
              placeholder="还有想一直记住的写法"
              onChange={(event) => setCustom(event.target.value)}
            />
            <button type="submit" className="text-button" disabled={!custom.trim()}>加上</button>
          </form>
        </section>
        <ol className="toc">
          {book.chapters.map((item) => {
            const locked = !open.has(item.chapter.chapter_id);
            const label = item.chapter.title;
            return (
              <li key={item.chapter.chapter_id}>
                <button
                  type="button"
                  className="toc-entry"
                  aria-label={label}
                  disabled={locked}
                  onClick={() => onOpen(item.chapter.chapter_id)}
                >
                  <span className="toc-index">{String(item.number).padStart(2, "0")}</span>
                  <span className="toc-copy">
                    <strong>{item.chapter.title}</strong>
                    <span>{item.chapter.learning_goal}</span>
                  </span>
                  <span className="toc-meta">
                    {locked ? "尚未开放" : `${item.chapter.estimated_minutes} 分钟`}
                    {!locked && <ArrowUpRight size={16} aria-hidden="true" />}
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      </main>
    </div>
  );
}
