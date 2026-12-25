import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import type { Turn, TurnEvent } from "../../services/turn-client";
import { ExecutionProgress } from "./ExecutionProgress";
import { TodoPanel } from "./TodoPanel";

function makeEvent(seq: number, kind: TurnEvent["kind"], overrides: Partial<TurnEvent> = {}): TurnEvent {
  return {
    seq,
    kind,
    text: "",
    tool_name: "",
    tool_call_id: "",
    parent_call_id: "",
    stage: "",
    actor: "",
    detail: "",
    success: null,
    received_at: Date.now(),
    ...overrides,
  };
}

const completedTurn: Turn = {
  turn_id: "t1",
  status: "completed",
  result: "done",
};

it("renders the parallel todo fixture and clears an empty replacement", async () => {
  const todos: NonNullable<Turn["todos"]> = [
    { content: "梳理需求", status: "completed" },
    { content: "实现 fixture 样本", status: "in_progress" },
    { content: "跑后台构建", status: "in_progress" },
    { content: "浏览器验收", status: "pending" },
  ];
  const { rerender } = render(<TodoPanel todos={todos} />);
  const header = screen.getByRole("button", { name: /1 已完成.*2 进行中.*1 待办/ });
  expect(header).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(header);
  expect(screen.getAllByRole("img", { name: "进行中" })).toHaveLength(2);
  rerender(<TodoPanel todos={[]} />);
  expect(screen.queryByRole("region")).toBeNull();

  const events = [
    makeEvent(0, "turn_started"),
    makeEvent(1, "todo/write", { todos: [{ content: "梳理需求", status: "pending" }] }),
    makeEvent(2, "tool_started", { tool_name: "write_todos", tool_call_id: "p" }),
    makeEvent(3, "todo/write", { tool_call_id: "p", todos }),
    makeEvent(4, "tool_finished", { tool_name: "write_todos", tool_call_id: "p", success: true }),
  ];
  rerender(<ExecutionProgress starting={false} connected turn={completedTurn} events={events} />);
  expect(screen.getByText("已完成 1/4 · 实现 fixture 样本")).toBeVisible();
  expect(screen.getByText("更新计划")).toBeVisible();
  expect(screen.getByText("+1")).toBeVisible();
  expect(screen.getByText("新增 3 · 更新 1")).toBeVisible();
});

it("pairs tool_started and tool_finished cleanly and renders tool failure status", async () => {
  const events: TurnEvent[] = [
    makeEvent(1, "model_started"),
    makeEvent(2, "tool_started", {
      tool_name: "web_search",
      tool_call_id: "ws-1",
      detail: "浏览器事件循环",
    }),
    makeEvent(3, "tool_finished", {
      tool_name: "web_search",
      tool_call_id: "ws-1",
      detail: "浏览器事件循环",
      success: true,
    }),
    makeEvent(4, "tool_started", {
      tool_name: "write_file",
      tool_call_id: "w-1",
      detail: "/workspace/work/chapters/01/chapter.json",
    }),
    makeEvent(5, "tool_finished", {
      tool_name: "write_file",
      tool_call_id: "w-1",
      detail: "/workspace/work/chapters/01/chapter.json",
      success: false,
    }),
    makeEvent(6, "book_saved", { success: true }),
    makeEvent(7, "turn_finished", { status: "completed" }),
  ];

  render(<ExecutionProgress starting={false} turn={completedTurn} events={events} connected />);

  const region = screen.getByRole("region", { name: "执行进度" });
  expect(within(region).getByText("4 步")).toBeInTheDocument();
  expect(within(region).getByText("搜索资料")).toBeInTheDocument();
  expect(within(region).getByText("写入文件 · 失败，待处理")).toBeInTheDocument();
  expect(within(region).getByText("work/chapters/01/chapter.json")).toBeInTheDocument();
});

it("groups workflow stages into collapsible sections with clean Chinese labels and hides noisy model_started rows", async () => {
  const events: TurnEvent[] = [
    makeEvent(1, "stage_started", { stage: "research", actor: "Researcher:primary_docs" }),
    makeEvent(2, "model_started", { stage: "research", actor: "Researcher:primary_docs" }),
    makeEvent(3, "stage_started", { stage: "research", actor: "Researcher:pedagogy" }),
    makeEvent(4, "stage_finished", { stage: "research", actor: "Researcher:primary_docs", success: true }),
    makeEvent(5, "stage_finished", { stage: "research", actor: "Researcher:pedagogy", success: false, text: "timeout" }),
    makeEvent(6, "stage_started", { stage: "interactive", actor: "InteractiveSpecialist:sim_three_pots_stress_test" }),
    makeEvent(7, "model_started", { stage: "interactive", actor: "InteractiveSpecialist:sim_three_pots_stress_test" }),
    makeEvent(8, "stage_finished", { stage: "interactive", actor: "InteractiveSpecialist:sim_three_pots_stress_test", success: true }),
    makeEvent(9, "turn_finished", { status: "completed" }),
  ];

  render(<ExecutionProgress starting={false} turn={completedTurn} events={events} connected />);

  const region = screen.getByRole("region", { name: "执行进度" });
  expect(within(region).getByText("2 阶段")).toBeInTheDocument();
  expect(within(region).getByText("一手文档调研")).toBeInTheDocument();
  expect(within(region).getByText("教学讲法调研 · timeout")).toBeInTheDocument();
  expect(within(region).getByText("制作交互组件 · sim_three_pots_stress_test")).toBeInTheDocument();
  expect(within(region).queryByText(/正在请求模型/)).not.toBeInTheDocument();
  expect(within(region).queryByText(/InteractiveSpecialist:/)).not.toBeInTheDocument();

  // Collapsing a stage hides its inner steps while keeping the stage header visible
  const interactiveToggle = within(region).getByRole("button", { name: /阶段 3B · 互动制作/ });
  expect(interactiveToggle).toHaveAttribute("aria-expanded", "true");
  await userEvent.click(interactiveToggle);
  expect(interactiveToggle).toHaveAttribute("aria-expanded", "false");
  expect(within(region).queryByText("制作交互组件 · sim_three_pots_stress_test")).not.toBeInTheDocument();
});
