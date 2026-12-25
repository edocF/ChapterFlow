import { useState } from "react";
import { LearningEventError, useOptionalLearningRuntime } from "./LearningRuntime";
import { AskCompanionButton } from "../components/reading/AskCompanionButton";
import { InlineFeedback } from "../components/interactive/InlineFeedback";
import { interactionAnchorId } from "../reading/anchors";

export type ScenarioOption = {
  id: string;
  label: string;
  feedback: string;
  next_state?: string;
};

export type ScenarioStep = {
  id: string;
  prompt: string;
  options: ScenarioOption[];
};

export type ScenarioSandboxProps = {
  interaction_id: string;
  title: string;
  steps: ScenarioStep[];
  summary?: string;
  telemetry_fields?: string[];
};

type StepOutcome = {
  stepId: string;
  optionId: string;
  optionLabel: string;
  feedback: string;
  nextState?: string;
};

export function ScenarioSandbox({
  interaction_id,
  title,
  steps,
  summary,
}: ScenarioSandboxProps) {
  const runtime = useOptionalLearningRuntime();
  const [stepIndex, setStepIndex] = useState(0);
  const [attempt, setAttempt] = useState(1);
  const [outcomes, setOutcomes] = useState<Record<string, StepOutcome>>({});
  const [currentState, setCurrentState] = useState<string | null>(null);

  const currentStep = steps[stepIndex];
  const currentOutcome = currentStep ? outcomes[currentStep.id] : undefined;
  const isLastStep = stepIndex >= steps.length - 1;
  const allCompleted = isLastStep && Boolean(currentOutcome);
  const anchor = interactionAnchorId(interaction_id);

  const chooseOption = (option: ScenarioOption) => {
    if (!currentStep) return;
    const completed = isLastStep;
    const payload: Record<string, unknown> = {
      kind: "scenario",
      step_id: currentStep.id,
      option_id: option.id,
      completed,
    };
    if (option.next_state) {
      payload.next_state = option.next_state;
    }
    if (runtime && !runtime.emit("answer_submitted", interaction_id, attempt, payload)) {
      return;
    }
    if (option.next_state) {
      setCurrentState(option.next_state);
    }
    setOutcomes((prev) => ({
      ...prev,
      [currentStep.id]: {
        stepId: currentStep.id,
        optionId: option.id,
        optionLabel: option.label,
        feedback: option.feedback,
        nextState: option.next_state,
      },
    }));
  };

  const reset = () => {
    setStepIndex(0);
    setOutcomes({});
    setCurrentState(null);
    setAttempt((prev) => prev + 1);
  };

  return (
    <section
      className="interaction-card scenario-sandbox"
      id={anchor}
      data-block-id={anchor}
      data-block-label={title}
      aria-labelledby={`${interaction_id}-title`}
    >
      <div className="interaction-index">
        情境决策沙盘 · 第 {Math.min(stepIndex + 1, steps.length)} / {steps.length} 步
      </div>
      <h3 id={`${interaction_id}-title`}>{title}</h3>
      <AskCompanionButton kind="question" elementId={anchor} label={title} excerpt={title} />

      {currentState && (
        <p className="scenario-state" aria-live="polite">
          当前状态：<code>{currentState}</code>
        </p>
      )}

      {currentStep && (
        <div className="scenario-step">
          <p className="scenario-prompt">{currentStep.prompt}</p>
          <div className="choice-list">
            {currentStep.options.map((option) => {
              const selected = currentOutcome?.optionId === option.id;
              return (
                <button
                  key={option.id}
                  type="button"
                  className={selected ? "choice-option is-selected" : "choice-option"}
                  aria-pressed={selected}
                  onClick={() => chooseOption(option)}
                >
                  {option.label}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {currentOutcome && (
        <InlineFeedback
          tone="neutral"
          title={currentOutcome.optionLabel}
          body={currentOutcome.feedback || "已记录该步骤选择。"}
        />
      )}

      <div className="interactive-demo-actions">
        {currentOutcome && !isLastStep && (
          <button
            type="button"
            className="primary-button"
            onClick={() => setStepIndex((prev) => Math.min(prev + 1, steps.length - 1))}
          >
            下一步
          </button>
        )}
        {allCompleted && (
          <button type="button" className="secondary-button" onClick={reset}>
            重新演练
          </button>
        )}
      </div>

      {allCompleted && summary && (
        <InlineFeedback tone="correct" title="演练复盘" body={summary} />
      )}

      {runtime && <LearningEventError interactionId={interaction_id} />}
    </section>
  );
}
