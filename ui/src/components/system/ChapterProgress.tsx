export function ChapterProgress({ current, total }: { current: number; total: number }) {
  const progress = total > 0 ? Math.round((current / total) * 100) : 0;
  return (
    <div className="chapter-progress" aria-label={`本章进度 ${progress}%`}>
      <span style={{ width: `${progress}%` }} />
    </div>
  );
}
