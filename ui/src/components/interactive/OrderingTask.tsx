import { ArrowDown, ArrowUp } from "lucide-react";
import { useState } from "react";
import { AskCompanionButton } from "../reading/AskCompanionButton";
import { LearningEventError, useLearningRuntime } from "../../chapter/LearningRuntime";
import { interactionAnchorId } from "../../reading/anchors";
import { InlineFeedback } from "./InlineFeedback";

type Item = { id: string; label: string };

export function OrderingTask({ prompt, interaction_id, items }: { prompt: string; interaction_id: string; items: Item[] }) {
  const runtime = useLearningRuntime();
  const [ordered, setOrdered] = useState(items);
  const [result, setResult] = useState<{ correct: boolean; explanation: string } | null>(null);

  const move = (index: number, delta: -1 | 1) => {
    const target = index + delta;
    if (target < 0 || target >= ordered.length || result) return;
    const next = [...ordered];
    [next[index], next[target]] = [next[target], next[index]];
    setOrdered(next);
    runtime.emit("answer_changed", interaction_id, 1, { order: next.map((item) => item.id) });
  };

  const submit = () => {
    const assessment = runtime.assessment[interaction_id];
    const order = ordered.map((item) => item.id);
    if (!runtime.emit("answer_submitted", interaction_id, 1, { order })) return;
    const correct = assessment?.kind === "ordering"
      && assessment.correct_item_ids.every((id, index) => order[index] === id);
    const explanation = assessment?.kind === "ordering" ? assessment.explanation : "该题需要进一步验证。";
    setResult({ correct, explanation });
    runtime.emit("answer_evaluated", interaction_id, 1, { correct });
  };

  const anchor = interactionAnchorId(interaction_id);

  return (
    <section className="interaction-card" id={anchor} data-block-id={anchor} data-block-label={prompt} aria-labelledby={`${interaction_id}-prompt`}>
      <div className="interaction-index">排序任务</div>
      <h3 id={`${interaction_id}-prompt`}>{prompt}</h3>
      <AskCompanionButton kind="question" elementId={anchor} label={prompt} excerpt={prompt} />
      <ol className="ordering-list" aria-label="当前顺序">
        {ordered.map((item, index) => (
          <li key={item.id}>
            <span className="order-number">{index + 1}</span>
            <span>{item.label}</span>
            <span className="move-actions">
              <button type="button" disabled={index === 0 || Boolean(result)} aria-label={`上移 ${item.label}`} onClick={() => move(index, -1)}><ArrowUp size={15} /></button>
              <button type="button" disabled={index === ordered.length - 1 || Boolean(result)} aria-label={`下移 ${item.label}`} onClick={() => move(index, 1)}><ArrowDown size={15} /></button>
            </span>
          </li>
        ))}
      </ol>
      {!result && <button type="button" className="primary-button" onClick={submit}>提交顺序</button>}
      {result && <InlineFeedback tone={result.correct ? "correct" : "incorrect"} title={result.correct ? "顺序正确" : "顺序还需要调整"} body={result.explanation} />}
      <LearningEventError interactionId={interaction_id} />
    </section>
  );
}
