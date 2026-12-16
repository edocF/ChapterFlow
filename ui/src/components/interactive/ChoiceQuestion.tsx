import { useState } from "react";
import { AskCompanionButton } from "../reading/AskCompanionButton";
import { LearningEventError, useLearningRuntime } from "../../chapter/LearningRuntime";
import { interactionAnchorId } from "../../reading/anchors";
import { InlineFeedback } from "./InlineFeedback";

type ChoiceQuestionProps = {
  prompt: string;
  selection: "single" | "multiple";
  options: Array<{ id: string; label: string }>;
  interaction_id: string;
};

function sameChoices(left: string[], right: string[]) {
  return left.length === right.length && [...left].sort().every((value, index) => value === [...right].sort()[index]);
}

type ChoiceSnapshot = {
  selected: string[];
  attempt: number;
  result: { correct: boolean; explanation: string; allowRetry: boolean } | null;
};

export function ChoiceQuestion({ prompt, selection, options, interaction_id }: ChoiceQuestionProps) {
  const runtime = useLearningRuntime();
  const snapshot = runtime.loadDraft<ChoiceSnapshot>(`${interaction_id}#choice`);
  const saved = runtime.loadDraft<{ selected?: string[] }>(interaction_id);
  const [selected, setSelected] = useState<string[]>(snapshot?.selected ?? saved?.selected ?? []);
  const [attempt, setAttempt] = useState(snapshot?.attempt ?? 1);
  const [result, setResult] = useState(snapshot?.result ?? null);

  const update = (optionId: string) => {
    if (result) return;
    const next = selection === "single"
      ? [optionId]
      : selected.includes(optionId)
        ? selected.filter((id) => id !== optionId)
        : [...selected, optionId];
    setSelected(next);
    runtime.saveDraft(interaction_id, { selected: next });
    runtime.emit("answer_changed", interaction_id, attempt, { selected: next });
  };

  const submit = () => {
    if (selected.length === 0) return;
    const assessment = runtime.assessment[interaction_id];
    const hintUsed = runtime.wasHintUsed(interaction_id);
    if (!runtime.emit("answer_submitted", interaction_id, attempt, { selected, hint_used: hintUsed })) return;

    if (!assessment || assessment.kind !== "choice") {
      setResult({ correct: false, explanation: "该题暂时无法自动评分，需要进一步验证。", allowRetry: false });
      runtime.emit("answer_evaluated", interaction_id, attempt, { correct: null, hint_used: hintUsed });
      return;
    }

    const correct = sameChoices(selected, assessment.correct_option_ids);
    const nextResult = { correct, explanation: assessment.explanation, allowRetry: assessment.allow_retry !== false };
    setResult(nextResult);
    runtime.saveDraft(`${interaction_id}#choice`, { selected, attempt, result: nextResult });
    runtime.emit("answer_evaluated", interaction_id, attempt, { correct, hint_used: hintUsed });
    runtime.clearDraft(interaction_id);
  };

  const retry = () => {
    const nextAttempt = attempt + 1;
    setAttempt(nextAttempt);
    setSelected([]);
    setResult(null);
    runtime.clearDraft(`${interaction_id}#choice`);
    runtime.emit("retry_started", interaction_id, nextAttempt);
  };

  const anchor = interactionAnchorId(interaction_id);

  return (
    <section className="interaction-card" id={anchor} data-block-id={anchor} data-block-label={prompt} aria-labelledby={`${interaction_id}-prompt`}>
      <div className="interaction-index">理解检查 · 尝试 {attempt}</div>
      <h3 id={`${interaction_id}-prompt`}>{prompt}</h3>
      <AskCompanionButton kind="question" elementId={anchor} label={prompt} excerpt={prompt} />
      <div className="choice-list">
        {options.map((option) => (
          <label key={option.id} className={selected.includes(option.id) ? "choice-option is-selected" : "choice-option"}>
            <input
              type={selection === "single" ? "radio" : "checkbox"}
              name={interaction_id}
              checked={selected.includes(option.id)}
              disabled={Boolean(result)}
              onChange={() => update(option.id)}
            />
            <span className="choice-control" aria-hidden="true" />
            <span>{option.label}</span>
          </label>
        ))}
      </div>
      {!result && <button type="button" className="primary-button" disabled={selected.length === 0} onClick={submit}>提交答案</button>}
      {result && (
        <>
          <InlineFeedback
            tone={result.correct ? "correct" : "incorrect"}
            title={result.correct ? "回答正确" : "还差一点"}
            body={result.explanation}
          />
          {!result.correct && result.allowRetry && <button type="button" className="secondary-button" onClick={retry}>再试一次</button>}
        </>
      )}
      <LearningEventError interactionId={interaction_id} />
    </section>
  );
}
