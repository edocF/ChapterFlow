import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ChapterRenderer } from "./ChapterRenderer";
import { LearningRuntimeProvider } from "./LearningRuntime";
import { parseChapterPackage } from "./adapter";
import { ScenarioSandbox } from "./ScenarioSandbox";
import { InteractiveDemo, parseSimulatorBridgeMessage } from "../components/interactive/InteractiveDemo";

describe("ScenarioSandbox", () => {
  const steps = [
    {
      id: "step-1",
      prompt: "队列延迟持续升高，第一步怎么处理？",
      options: [
        {
          id: "bound",
          label: "限制队列上限",
          feedback: "及时向上游传递背压，避免内存雪崩。",
          next_state: "backpressure_active",
        },
        {
          id: "expand",
          label: "把队列扩容十倍",
          feedback: "只是延后了 OOM，同时放大尾延迟。",
          next_state: "latency_bloated",
        },
      ],
    },
    {
      id: "step-2",
      prompt: "上游收到背压信号后，下一步应该？",
      options: [
        {
          id: "shed",
          label: "按优先级降级或限流",
          feedback: "保护核心请求路径并保持稳态吞吐。",
          next_state: "steady_state",
        },
      ],
    },
  ];

  it("renders steps sequentially, updates feedback/next_state, shows summary, and emits LearningEvents", async () => {
    const onEvent = vi.fn();
    render(
      <LearningRuntimeProvider chapterId="ch-1" chapterVersion={1} assessment={{}} onEvent={onEvent}>
        <ScenarioSandbox
          interaction_id="scn-backpressure"
          title="背压决策演练"
          steps={steps}
          summary="合理限流与背压能稳定系统吞吐。"
          telemetry_fields={["kind", "step_id", "option_id", "completed"]}
        />
      </LearningRuntimeProvider>,
    );

    expect(screen.getByRole("heading", { name: "背压决策演练" })).toBeInTheDocument();
    expect(screen.getByText("队列延迟持续升高，第一步怎么处理？")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "限制队列上限" }));

    expect(screen.getByText("及时向上游传递背压，避免内存雪崩。")).toBeInTheDocument();
    expect(screen.getByText(/backpressure_active/)).toBeInTheDocument();
    expect(onEvent).toHaveBeenCalledWith(
      expect.objectContaining({
        type: "answer_submitted",
        interaction_id: "scn-backpressure",
        attempt: 1,
        payload: expect.objectContaining({
          kind: "scenario",
          step_id: "step-1",
          option_id: "bound",
          completed: false,
        }),
      }),
    );

    await userEvent.click(screen.getByRole("button", { name: "下一步" }));
    expect(screen.getByText("上游收到背压信号后，下一步应该？")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "按优先级降级或限流" }));
    expect(screen.getByText("保护核心请求路径并保持稳态吞吐。")).toBeInTheDocument();
    expect(screen.getByText("合理限流与背压能稳定系统吞吐。")).toBeInTheDocument();
    expect(onEvent).toHaveBeenLastCalledWith(
      expect.objectContaining({
        type: "answer_submitted",
        interaction_id: "scn-backpressure",
        attempt: 1,
        payload: expect.objectContaining({
          kind: "scenario",
          step_id: "step-2",
          option_id: "shed",
          completed: true,
        }),
      }),
    );
  });

  it("parses and renders ScenarioSandbox inside ChapterRenderer", async () => {
    const onEvent = vi.fn();
    const parsed = parseChapterPackage({
      schema_version: "chapter-package-v1",
      chapter_id: "ch-scenario",
      version: 1,
      title: "情境演练章节",
      learning_goal: "掌握背压处理顺序",
      estimated_minutes: 15,
      warnings: ["降级提示"],
      render_spec: {
        root: "root",
        elements: {
          root: { type: "ChapterRoot", props: {}, children: ["sec"] },
          sec: { type: "Section", props: { title: "实战演练" }, children: ["scn"] },
          scn: {
            type: "ScenarioSandbox",
            props: {
              interaction_id: "scn-1",
              title: "背压排障",
              steps,
              summary: "演练完成。",
            },
            children: [],
          },
        },
      },
      assessment: {},
      sources: [],
      handoff: { summary: "完成", next_focus: "继续" },
    });

    expect(parsed.ok).toBe(true);
    if (!parsed.ok) throw new Error("Expected valid package with ScenarioSandbox");

    render(<ChapterRenderer chapter={parsed.chapter} assessment={{}} onEvent={onEvent} />);
    expect(screen.getByRole("heading", { name: "背压排障" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "限制队列上限" }));
    expect(onEvent).toHaveBeenCalledTimes(1);
  });
});

describe("parseSimulatorBridgeMessage and InteractiveDemo telemetry bridge", () => {
  it("accepts valid sandboxed telemetry and filters to allowedFields", () => {
    const event = new MessageEvent("message", {
      origin: "null",
      data: {
        type: "chapterflow:telemetry",
        interaction_id: "sim-1",
        payload: { depth: 4, dropped: 1, secret_extra: "ignore-me" },
      },
    });
    const parsed = parseSimulatorBridgeMessage(event, "sim-1", new Set(["depth", "dropped"]));
    expect(parsed).toEqual({ depth: 4, dropped: 1 });
  });

  it("drops malformed, wrong-origin, wrong-type, wrong-id, non-finite, and >8192-byte messages", () => {
    const allowed = new Set(["depth", "note"]);
    const cases: MessageEvent[] = [
      new MessageEvent("message", {
        origin: "https://untrusted.example",
        data: { type: "chapterflow:telemetry", interaction_id: "sim-1", payload: { depth: 1 } },
      }),
      new MessageEvent("message", { origin: "null", data: "{not valid json" }),
      new MessageEvent("message", { origin: "null", data: ["array"] }),
      new MessageEvent("message", {
        origin: "null",
        data: { type: "other:type", interaction_id: "sim-1", payload: { depth: 1 } },
      }),
      new MessageEvent("message", {
        origin: "null",
        data: { type: "chapterflow:telemetry", interaction_id: "wrong-id", payload: { depth: 1 } },
      }),
      new MessageEvent("message", {
        origin: "null",
        data: { type: "chapterflow:telemetry", interaction_id: "sim-1", payload: "not-object" },
      }),
      new MessageEvent("message", {
        origin: "null",
        data: { type: "chapterflow:telemetry", interaction_id: "sim-1", payload: { depth: Number.NaN } },
      }),
      new MessageEvent("message", {
        origin: "null",
        data: { type: "chapterflow:telemetry", interaction_id: "sim-1", payload: { depth: Number.POSITIVE_INFINITY } },
      }),
      new MessageEvent("message", {
        origin: "null",
        data: {
          type: "chapterflow:telemetry",
          interaction_id: "sim-1",
          payload: { note: "x".repeat(9000) },
        },
      }),
      new MessageEvent("message", {
        origin: "null",
        data: {
          type: "chapterflow:telemetry",
          interaction_id: "sim-1",
          payload: { only_unlisted: 42 },
        },
      }),
    ];

    for (const msg of cases) {
      expect(parseSimulatorBridgeMessage(msg, "sim-1", allowed)).toBeNull();
    }
  });

  it("drops empty payload and __proto__-only payload even when allowedFields is omitted", () => {
    const emptyPayloadMsg = new MessageEvent("message", {
      origin: "null",
      data: { type: "chapterflow:telemetry", interaction_id: "sim-1", payload: {} },
    });
    expect(parseSimulatorBridgeMessage(emptyPayloadMsg, "sim-1")).toBeNull();

    const protoOnlyPayload = Object.defineProperty({}, "__proto__", {
      value: { polluted: true },
      enumerable: true,
      configurable: true,
    });
    const protoOnlyMsg = new MessageEvent("message", {
      origin: "null",
      data: { type: "chapterflow:telemetry", interaction_id: "sim-1", payload: protoOnlyPayload },
    });
    expect(parseSimulatorBridgeMessage(protoOnlyMsg, "sim-1")).toBeNull();
  });

  it("forwards valid postMessage telemetry to LearningRuntime and drops invalid ones without throwing", async () => {
    const onEvent = vi.fn();
    render(
      <LearningRuntimeProvider chapterId="ch-1" chapterVersion={1} assessment={{}} onEvent={onEvent}>
        <InteractiveDemo
          title="队列模拟器"
          html="<div>sim</div>"
          interaction_id="sim-queue"
          telemetry_fields={["depth"]}
        />
      </LearningRuntimeProvider>,
    );

    // Before starting, messages are ignored
    act(() => {
      window.dispatchEvent(
        new MessageEvent("message", {
          origin: "null",
          data: { type: "chapterflow:telemetry", interaction_id: "sim-queue", payload: { depth: 1 } },
        }),
      );
    });
    expect(onEvent).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: "启动交互" }));

    // Invalid messages while running are silently dropped
    act(() => {
      window.dispatchEvent(new MessageEvent("message", { origin: "null", data: "{bad json" }));
      window.dispatchEvent(
        new MessageEvent("message", {
          origin: "null",
          data: { type: "chapterflow:telemetry", interaction_id: "other", payload: { depth: 2 } },
        }),
      );
      window.dispatchEvent(
        new MessageEvent("message", {
          origin: "null",
          data: { type: "chapterflow:telemetry", interaction_id: "sim-queue", payload: { depth: Number.NaN } },
        }),
      );
      window.dispatchEvent(
        new MessageEvent("message", {
          origin: "null",
          data: { type: "chapterflow:telemetry", interaction_id: "sim-queue", payload: { depth: "a".repeat(8500) } },
        }),
      );
    });
    expect(onEvent).not.toHaveBeenCalled();

    // Valid message is filtered and emitted
    act(() => {
      window.dispatchEvent(
        new MessageEvent("message", {
          origin: "null",
          data: {
            type: "chapterflow:telemetry",
            interaction_id: "sim-queue",
            payload: { depth: 5, extra: "dropped" },
          },
        }),
      );
    });
    expect(onEvent).toHaveBeenCalledTimes(1);
    expect(onEvent).toHaveBeenCalledWith(
      expect.objectContaining({
        type: "answer_submitted",
        interaction_id: "sim-queue",
        attempt: 1,
        payload: { depth: 5 },
      }),
    );
  });
});
