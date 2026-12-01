import { SaveState } from "../system/SaveState";
import { useReadingSession } from "../../reading/ReadingSession";

export function LearningInfoPanel({ evidenceCount }: { evidenceCount: number }) {
  const session = useReadingSession();

  return (
    <div className="info-panel">
      <header className="panel-heading">
        <p className="eyebrow">学习信息</p>
        <h2>{session.chapterTitle}</h2>
      </header>
      <section>
        <p className="eyebrow">本章目标</p>
        <p>{session.learningGoal}</p>
        <p>预计 {session.estimatedMinutes} 分钟</p>
      </section>
      <section>
        <p className="eyebrow">前章衔接</p>
        <p>{session.bridge}</p>
      </section>
      <section>
        <p className="eyebrow">学习证据</p>
        <p>当前采集了 {evidenceCount} 条，留给编写者判断下一步。</p>
        <SaveState status="saved" />
      </section>
      <section>
        <p className="eyebrow">来源</p>
        {session.sources.length === 0 && <p>这一章没有单独列出外部来源。</p>}
        <ul className="source-links">
          {session.sources.map((source) => (
            <li key={source.url}>
              <a href={source.url} target="_blank" rel="noreferrer noopener">{source.title}</a>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
