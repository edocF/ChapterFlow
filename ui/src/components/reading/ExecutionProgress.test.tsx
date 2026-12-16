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
    makeEvent(2, "tool_started", { tool_name: "todo_write", tool_call_id: "p" }),
    makeEvent(3, "todo/write", { tool_call_id: "p", todos }),
    makeEvent(4, "tool_finished", { tool_name: "todo_write", tool_call_id: "p", success: true }),
  ];
  rerender(<ExecutionProgress starting={false} connected turn={completedTurn} events={events} />);
  expect(screen.getByText("已完成 1/4 · 实现 fixture 样本")).toBeVisible();
  expect(screen.getByText("+1")).toBeVisible();
  expect(screen.getByText("新增 3 · 更新 1")).toBeVisible();
});

it("pairs tool_started and tool_finished cleanly and lets users drill into deep_search internal turns", async () => {
  const user = userEvent.setup();
  const events: TurnEvent[] = [
    makeEvent(1, "model_started"),
    makeEvent(2, "tool_started", {
      tool_name: "deep_search",
      tool_call_id: "ds-1",
      detail: "浏览器事件循环",
    }),
    makeEvent(3, "research_step", {
      parent_call_id: "ds-1",
      stage: "brief",
      actor: "规划",
      text: "研究简报已生成",
      detail: "拆解宏任务与微任务两个维度",
      success: true,
    }),
    makeEvent(4, "research_step", {
      parent_call_id: "ds-1",
      stage: "supervisor_plan",
      actor: "主管",
      text: "正在并行调研 2 个子方向…",
      detail: "宏任务 / 微任务",
    }),
    makeEvent(5, "research_step", {
      parent_call_id: "ds-1",
      stage: "worker_started",
      actor: "研究员 1",
      text: "开始调研：宏任务",
    }),
    makeEvent(6, "research_step", {
      parent_call_id: "ds-1",
      stage: "worker_search",
      actor: "研究员 1",
      text: "检索：event loop task",
      detail: "读到 2 篇正文",
      success: true,
    }),
    makeEvent(7, "research_step", {
      parent_call_id: "ds-1",
      stage: "worker_started",
      actor: "研究员 2",
      text: "开始调研：微任务",
    }),
    makeEvent(8, "research_step", {
      parent_call_id: "ds-1",
      stage: "verify_pack",
      actor: "核验",
      text: "研究核验完成：保留 4 条可核验发现，来自 2 篇已读来源。",
      detail: "检索词 2 个 · 缺口 0 项",
      success: true,
    }),
    makeEvent(9, "research_step", {
      parent_call_id: "ds-1",
      stage: "write_report",
      actor: "报告",
      text: "研究报告已生成，引用编号已检查",
      success: true,
    }),
    makeEvent(10, "tool_finished", {
      tool_name: "deep_search",
      tool_call_id: "ds-1",
      detail: "浏览器事件循环",
      success: true,
    }),
    makeEvent(11, "tool_started", {
      tool_name: "write_file",
      tool_call_id: "w-1",
      detail: "/workspace/work/chapters/01/chapter.json",
    }),
    makeEvent(12, "tool_finished", {
      tool_name: "write_file",
      tool_call_id: "w-1",
      detail: "/workspace/work/chapters/01/chapter.json",
      success: false,
    }),
    makeEvent(13, "book_saved", { success: true }),
    makeEvent(14, "turn_finished", { status: "completed" }),
  ];

  render(<ExecutionProgress starting={false} turn={completedTurn} events={events} connected />);

  const region = screen.getByRole("region", { name: "执行进度" });
  expect(within(region).getByText("4 步")).toBeInTheDocument();
  expect(within(region).getByText("写入文件 · 失败，待处理")).toBeInTheDocument();
  expect(within(region).getByText("work/chapters/01/chapter.json")).toBeInTheDocument();

  // Clicking into deep_search reveals internal supervisor + parallel workers + verification steps
  const drillButton = within(region).getByRole("button", { name: /深度研究/ });
  expect(drillButton).toHaveTextContent("内部 7 步");
  await user.click(drillButton);

  const traceView = screen.getByLabelText("深度研究内部过程");
  expect(within(traceView).getByText("规划与主管调度")).toBeInTheDocument();
  expect(within(traceView).getByText("研究简报已生成")).toBeInTheDocument();
  expect(within(traceView).getByText("研究员 1")).toBeInTheDocument();
  expect(within(traceView).getByText("检索：event loop task")).toBeInTheDocument();
  expect(within(traceView).getByText("研究员 2")).toBeInTheDocument();
  expect(within(traceView).getByText("核验与研究报告")).toBeInTheDocument();
  expect(within(traceView).getByText("研究报告已生成，引用编号已检查")).toBeInTheDocument();
  expect(within(traceView).queryByText("报告")).not.toBeInTheDocument();

  // Clicking back returns to the parent turn timeline
  await user.click(within(traceView).getByRole("button", { name: "返回执行流程" }));
  expect(screen.queryByLabelText("深度研究内部过程")).not.toBeInTheDocument();
  expect(within(region).getByText("写入文件 · 失败，待处理")).toBeInTheDocument();
});
