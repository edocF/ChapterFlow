import { useState } from "react";
import { AskCompanionButton } from "../reading/AskCompanionButton";
import { LearningEventError, useLearningRuntime } from "../../chapter/LearningRuntime";
import { interactionAnchorId } from "../../reading/anchors";
import { InlineFeedback } from "./InlineFeedback";

export function ShortAnswer({
  prompt,
  interaction_id,
  placeholder = "写下你的回答……",
  min_length = 1,
}: {
  prompt: string;
  interaction_id: string;
  placeholder?: string;
  min_length?: number;
}) {
  const runtime = useLearningRuntime();
  const submittedSnapshot = runtime.loadDraft<{ answer: string }>(`${interaction_id}#submitted`);
  const saved = runtime.loadDraft<{ answer?: string }>(interaction_id);
  const [answer, setAnswer] = useState(submittedSnapshot?.answer ?? saved?.answer ?? "");
  const [submitted, setSubmitted] = useState(Boolean(submittedSnapshot));

  const update = (value: string) => {
    setAnswer(value);
    runtime.saveDraft(interaction_id, { answer: value });
    runtime.emit("answer_changed", interaction_id, 1, { answer: value });
  };

  const submit = () => {
    if (answer.trim().length < min_length) return;
    if (!runtime.emit("answer_submitted", interaction_id, 1, { answer: answer.trim(), evaluation: "pending" })) return;
    runtime.saveDraft(`${interaction_id}#submitted`, { answer: answer.trim() });
    runtime.clearDraft(interaction_id);
    setSubmitted(true);
  };

  const anchor = interactionAnchorId(interaction_id);

  return (
    <section className="interaction-card short-answer" id={anchor} data-block-id={anchor} data-block-label={prompt} aria-labelledby={`${interaction_id}-prompt`}>
      <div className="interaction-index">解释一下</div>
      <h3 id={`${interaction_id}-prompt`}>{prompt}</h3>
      <AskCompanionButton kind="question" elementId={anchor} label={prompt} excerpt={prompt} />
      <textarea
        value={answer}
        placeholder={placeholder}
        disabled={submitted}
        onChange={(event) => update(event.target.value)}
      />
      <LearningEventError interactionId={interaction_id} />
      {!submitted && <button type="button" className="primary-button" disabled={answer.trim().length < min_length} onClick={submit}>提交回答</button>}
      {submitted && <InlineFeedback tone="pending" title="已提交，系统会结合后续表现进一步验证" body="开放回答不会仅凭关键词直接判定掌握。" />}
    </section>
  );
}
