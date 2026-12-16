import { useState } from "react";
import { AskCompanionButton } from "../reading/AskCompanionButton";
import { LearningEventError, useLearningRuntime } from "../../chapter/LearningRuntime";
import { interactionAnchorId } from "../../reading/anchors";
import { InlineFeedback } from "./InlineFeedback";

type Item = { id: string; label: string };

export function MatchingTask({
  prompt,
  interaction_id,
  left,
  right,
}: {
  prompt: string;
  interaction_id: string;
  left: Item[];
  right: Item[];
}) {
  const runtime = useLearningRuntime();
  const [pairs, setPairs] = useState<Record<string, string>>({});
  const [result, setResult] = useState<{ correct: boolean; explanation: string } | null>(null);

  const update = (leftId: string, rightId: string) => {
    const next = { ...pairs, [leftId]: rightId };
    setPairs(next);
    runtime.emit("answer_changed", interaction_id, 1, { pairs: next });
  };

  const submit = () => {
    const assessment = runtime.assessment[interaction_id];
    if (!runtime.emit("answer_submitted", interaction_id, 1, { pairs })) return;
    const correct = assessment?.kind === "matching"
      && Object.entries(assessment.correct_pairs).every(([leftId, rightId]) => pairs[leftId] === rightId);
    const explanation = assessment?.kind === "matching" ? assessment.explanation : "该题需要进一步验证。";
    setResult({ correct, explanation });
    runtime.emit("answer_evaluated", interaction_id, 1, { correct });
  };

  const anchor = interactionAnchorId(interaction_id);

  return (
    <section className="interaction-card" id={anchor} data-block-id={anchor} data-block-label={prompt} aria-labelledby={`${interaction_id}-prompt`}>
      <div className="interaction-index">配对任务</div>
      <h3 id={`${interaction_id}-prompt`}>{prompt}</h3>
      <AskCompanionButton kind="question" elementId={anchor} label={prompt} excerpt={prompt} />
      <div className="matching-list">
        {left.map((item) => (
          <label key={item.id}>
            <span>{item.label}</span>
            <select
              aria-label={`为 ${item.label} 选择匹配项`}
              value={pairs[item.id] ?? ""}
              disabled={Boolean(result)}
              onChange={(event) => update(item.id, event.target.value)}
            >
              <option value="">选择匹配项</option>
              {right.map((candidate) => <option key={candidate.id} value={candidate.id}>{candidate.label}</option>)}
            </select>
          </label>
        ))}
      </div>
      {!result && <button type="button" className="primary-button" disabled={Object.keys(pairs).length !== left.length} onClick={submit}>提交配对</button>}
      {result && <InlineFeedback tone={result.correct ? "correct" : "incorrect"} title={result.correct ? "配对正确" : "有些配对需要调整"} body={result.explanation} />}
      <LearningEventError interactionId={interaction_id} />
    </section>
  );
}
