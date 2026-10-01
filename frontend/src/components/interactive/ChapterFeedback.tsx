import { useState } from "react";
import { useLearningRuntime } from "../../chapter/LearningRuntime";

type Difficulty = "too_easy" | "just_right" | "too_hard";

export function ChapterFeedback({ interaction_id, prompt = "这一章的学习体验怎么样？" }: { interaction_id: string; prompt?: string }) {
  const runtime = useLearningRuntime();
  const [difficulty, setDifficulty] = useState<Difficulty | null>(null);
  const [comment, setComment] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const submit = () => {
    if (!difficulty) return;
    runtime.emit("chapter_feedback_submitted", interaction_id, 1, { difficulty, comment: comment.trim() });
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
      {!submitted
        ? <button type="button" className="primary-button" disabled={!difficulty} onClick={submit}>提交章节反馈</button>
        : <p className="feedback-saved" role="status">反馈已记录</p>}
    </section>
  );
}
