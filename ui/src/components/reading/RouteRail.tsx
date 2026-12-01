import { useReadingSession } from "../../reading/ReadingSession";

export function RouteRail({
  evidenceCount,
  onOpenChapter,
}: {
  evidenceCount: number;
  onOpenChapter: () => void;
}) {
  const session = useReadingSession();

  return (
    <div className="route-rail">
      <header className="panel-heading">
        <p className="eyebrow">目录</p>
        <h2>{session.taskTitle}</h2>
      </header>
      <ol className="route-list">
        {session.chapters.map((chapter) => (
          <li key={chapter.id}>
            <button
              type="button"
              disabled={!chapter.unlocked}
              aria-current={chapter.id === session.chapterId ? "page" : undefined}
              onClick={() => {
                session.switchChapter(chapter.id);
                onOpenChapter();
              }}
            >
              <span className="route-index">{String(chapter.number).padStart(2, "0")}</span>
              <span>
                <strong>{chapter.title}</strong>
                {!chapter.unlocked && <small>尚未开放</small>}
              </span>
            </button>
          </li>
        ))}
      </ol>
      <p className="route-node">当前路线：{session.currentNodeTitle}</p>
      <p className="evidence-count">已记录 {evidenceCount} 条学习证据</p>
    </div>
  );
}
