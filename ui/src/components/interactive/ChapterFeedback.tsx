import { useState } from "react";
import { LearningEventError, useLearningRuntime } from "../../chapter/LearningRuntime";

type Difficulty = "too_easy" | "just_right" | "too_hard";

export function ChapterFeedback({ interaction_id, prompt = "这一章的学习体验怎么样？" }: { interaction_id: string; prompt?: string }) {
  const runtime = useLearningRuntime();
  const saved = runtime.loadDraft<{ difficulty: Difficulty; comment: string; submitted: boolean }>(`${interaction_id}#feedback`);
  const [difficulty, setDifficulty] = useState<Difficulty | null>(saved?.difficulty ?? null);
  const [comment, setComment] = useState(saved?.comment ?? "");
  const [submitted, setSubmitted] = useState(Boolean(saved?.submitted));

  const submit = () => {
    if (!difficulty || submitted) return;
    const nextComment = comment.trim();
    if (!runtime.emit("chapter_feedback_submitted", interaction_id, 1, { difficulty, comment: nextComment })) return;
    runtime.saveDraft(`${interaction_id}#feedback`, { difficulty, comment: nextComment, submitted: true });
    setSubmitted(true);
  };

  return (
    <section className="chapter-feedback">
      <h3>{prompt}</h3>
      <div className="difficulty-options" aria-label="章节难度">
        {([
          ["too_easy", "太简单"],
          ["just_right", "难度合适"],
          ["too_hard", "太难"],
        ] as const).map(([value, label]) => (
          <button key={value} type="button" className={difficulty === value ? "is-selected" : undefined} onClick={() => setDifficulty(value)}>{label}</button>
        ))}
      </div>
      <label>
        <span>还想告诉 Agent 什么？</span>
        <textarea value={comment} disabled={submitted} placeholder="例如：希望多一些案例，或换一种解释方式……" onChange={(event) => setComment(event.target.value)} />
      </label>
      <LearningEventError interactionId={interaction_id} />
      {!submitted
        ? <button type="button" className="primary-button" disabled={!difficulty} onClick={submit}>提交章节反馈</button>
        : <p className="feedback-saved" role="status">反馈已记录</p>}
    </section>
  );
}
