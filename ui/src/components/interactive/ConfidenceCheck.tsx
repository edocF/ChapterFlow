import { useState } from "react";
import { useLearningRuntime } from "../../chapter/LearningRuntime";

const confidenceLabels = ["完全没把握", "不太有把握", "一半把握", "比较有把握", "非常有把握"];

export function ConfidenceCheck({ interaction_id, prompt = "你对当前理解有多大把握？" }: { interaction_id: string; prompt?: string }) {
  const runtime = useLearningRuntime();
  const [value, setValue] = useState<number | null>(null);

  const choose = (next: number) => {
    setValue(next);
    runtime.emit("confidence_submitted", interaction_id, 1, { value: next });
  };

  return (
    <fieldset className="confidence-check">
      <legend>{prompt}</legend>
      <div>
        {confidenceLabels.map((label, index) => {
          const number = index + 1;
          return (
            <label key={number} className={value === number ? "is-selected" : undefined}>
              <input type="radio" name={interaction_id} checked={value === number} onChange={() => choose(number)} aria-label={`${number}，${label}`} />
              <span>{number}</span>
            </label>
          );
        })}
      </div>
      <small>{value ? confidenceLabels[value - 1] : "选择 1～5"}</small>
    </fieldset>
  );
}
