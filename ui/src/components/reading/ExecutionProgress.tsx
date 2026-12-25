import { useEffect, useMemo, useState } from "react";
import {
  BookCheck,
  Check,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  Cpu,
  Eye,
  FileText,
  Globe,
  Image,
  LoaderCircle,
  Terminal,
  Wrench,
} from "lucide-react";
import { TodoChange } from "./TodoPanel";
import type { Turn, TurnEvent } from "../../services/turn-client";

const tools: Record<string, string> = {
  read_file: "读取文件",
  write_file: "写入文件",
  edit_file: "修改文件",
  list_dir: "浏览目录",
  exec: "运行命令",
  web_search: "搜索资料",
  image_search: "搜索配图",
  inspect_image: "查看图片",
  web_fetch: "读取网页",
  spawn_subagent: "启动子任务",
  wait_subagent: "等待子任务",
  ask_user: "准备向你提问",
  write_todos: "更新计划",
  todo_write: "更新计划",
  read_folded_result: "查阅先前的工具结果",
  read_blueprint: "读取全书蓝图",
  update_blueprint: "更新全书蓝图",
  inspect_local_render: "查看渲染截图",
  inspect_render_image: "查看渲染截图",
  publish_book: "发布书本",
};

const stageNames: Record<string, string> = {
  research: "阶段 1 · 资料调研",
  architect: "阶段 2 · 教学设计",
  author: "阶段 3A · 正文深编",
  interactive: "阶段 3B · 互动制作",
  review: "阶段 4 · 双审校门禁",
};

const researchTrackNames: Record<string, string> = {
  primary_docs: "一手文档调研",
  pedagogy: "教学讲法调研",
  real_cases: "真实案例调研",
  misconceptions: "常见误区调研",
};

function stageTitle(stage: string): string {
  return stageNames[stage] ?? stage;
}

function actorLabel(actor: string, stage = ""): string {
  if (!actor) return stage ? stageTitle(stage) : "处理中";
  if (actor.startsWith("Researcher:")) {
    const track = actor.slice("Researcher:".length);
    return researchTrackNames[track] ?? `资料调研（${track}）`;
  }
  if (actor === "SupplementalResearcher") return "补充定向调研";
  if (actor === "ResearchSynthesizer") return "整编调研简报";
  if (actor === "PedagogicalArchitect") return "规划章节剧本与互动";
  if (actor === "LeadAuthor:assessment") return "编写随堂自测";
  if (actor.startsWith("LeadAuthor:")) {
    const section = actor.slice("LeadAuthor:".length);
    return `撰写小节 · ${section}`;
  }
  if (actor.startsWith("InteractiveSpecialist:")) {
    const comp = actor.slice("InteractiveSpecialist:".length);
    return `制作交互组件 · ${comp}`;
  }
  if (actor === "SimulatedReader") return "模拟读者盲测";
  if (actor === "VisualLayoutCritic") return "视觉与排版审查";
  return actor;
}

type StepStatus = "running" | "done" | "error";

type TimelineStep = {
  id: string;
  seq: number;
  kind: TurnEvent["kind"];
  toolName: string;
  stage: string;
  actor: string;
  label: string;
  detail: string;
  status: StepStatus;
  researchSteps: TurnEvent[];
  todos?: NonNullable<Turn["todos"]>;
  previous?: NonNullable<Turn["todos"]>;
};

type StageGroup = {
  key: string;
  stage: string;
  title: string;
  status: StepStatus;
  steps: TimelineStep[];
};

function toolLabel(name: string): string {
  return tools[name] ?? `调用 ${name}`;
}

function eventLabel(event: TurnEvent): string {
  switch (event.kind) {
    case "turn_started": return "请求已接收";
    case "todo/write": return "计划已更新";
    case "model_started":
      return event.stage ? stageTitle(event.stage) : "正在请求模型，等待响应";
    case "stage_started":
      return event.stage ? stageTitle(event.stage) : actorLabel(event.actor);
    case "stage_finished": {
      const base = event.stage ? stageTitle(event.stage) : actorLabel(event.actor);
      return event.success === false ? `${base} · 失败` : `${base} · 完成`;
    }
    case "sandbox_preparing": return "正在准备沙箱";
    case "tool_started": return toolLabel(event.tool_name);
    case "tool_finished": {
      const base = toolLabel(event.tool_name);
      return event.success === false ? `${base} · ${event.text || "失败，待处理"}` : base;
    }
    case "research_step": return event.text || "深度研究进展";
    case "book_validating": return event.success === false ? event.text : "正在校验书稿";
    case "book_saving": return "正在保存书本";
    case "book_saved": return "书本已保存";
    case "user_input_requested": return "等待你的回答";
    case "turn_finished":
      return {
        completed: "本次执行已完成",
        failed: "执行失败",
        cancelled: "执行已停止",
        waiting: "等待你的回答",
        running: "正在执行",
      }[event.status ?? "completed"];
    case "message": return event.text;
  }
}

function buildTimeline(events: TurnEvent[], turnRunning: boolean): TimelineStep[] {
  const steps: TimelineStep[] = [];
  const toolById = new Map<string, TimelineStep>();
  const stageStacks = new Map<string, TimelineStep[]>();

  let previous: NonNullable<Turn["todos"]> | undefined = events[0]?.seq === 0 ? [] : undefined;
  for (const event of events) {
    if (event.kind === "message" || event.kind === "turn_started" || event.kind === "research_step") continue;
    if (event.kind === "todo/write") {
      if (event.todos) {
        const row = toolById.get(event.tool_call_id);
        if (row) {
          row.todos = event.todos;
          row.previous = previous;
        }
        previous = event.todos;
      }
      continue;
    }

    if (event.kind === "stage_started") {
      const prevModel = steps.at(-1);
      if (prevModel?.kind === "model_started" && prevModel.status === "running") {
        prevModel.status = "done";
      }
      const key = `${event.stage}:${event.actor}`;
      const step: TimelineStep = {
        id: `stage:${event.seq}`,
        seq: event.seq,
        kind: "stage_started",
        toolName: "",
        stage: event.stage,
        actor: event.actor,
        label: actorLabel(event.actor, event.stage),
        detail: (event.detail || event.text).replace(/^\/workspace\//, ""),
        status: "running",
        researchSteps: [],
      };
      steps.push(step);
      const bucket = stageStacks.get(key) ?? [];
      bucket.push(step);
      stageStacks.set(key, bucket);
      continue;
    }

    if (event.kind === "stage_finished") {
      const prevModel = steps.at(-1);
      if (prevModel?.kind === "model_started" && prevModel.status === "running") {
        prevModel.status = "done";
      }
      const key = `${event.stage}:${event.actor}`;
      const bucket = stageStacks.get(key);
      const existing = bucket?.pop();
      const failed = event.success === false;
      const base = actorLabel(event.actor, event.stage);
      if (existing) {
        existing.status = failed ? "error" : "done";
        existing.label = failed ? `${base} · ${event.text || "失败"}` : base;
        if (!existing.detail && (event.detail || event.text) && !failed) {
          existing.detail = (event.detail || event.text).replace(/^\/workspace\//, "");
        }
      } else {
        steps.push({
          id: `stage_fin:${event.seq}`,
          seq: event.seq,
          kind: "stage_finished",
          toolName: "",
          stage: event.stage,
          actor: event.actor,
          label: failed ? `${base} · ${event.text || "失败"}` : base,
          detail: event.detail.replace(/^\/workspace\//, ""),
          status: failed ? "error" : "done",
          researchSteps: [],
        });
      }
      continue;
    }

    if (event.kind === "tool_started") {
      const step: TimelineStep = {
        id: event.tool_call_id || `tool:${event.seq}`,
        seq: event.seq,
        kind: "tool_started",
        toolName: event.tool_name,
        stage: event.stage,
        actor: event.actor,
        label: toolLabel(event.tool_name),
        detail: event.detail.replace(/^\/workspace\//, ""),
        status: "running",
        researchSteps: [],
      };
      steps.push(step);
      if (event.tool_call_id) toolById.set(event.tool_call_id, step);
      continue;
    }

    if (event.kind === "tool_finished") {
      const existing = event.tool_call_id ? toolById.get(event.tool_call_id) : undefined;
      const failed = event.success === false;
      if (existing) {
        existing.status = failed ? "error" : "done";
        existing.label = failed
          ? `${toolLabel(event.tool_name)} · ${event.text || "失败，待处理"}`
          : toolLabel(event.tool_name);
        if (!existing.detail && event.detail) {
          existing.detail = event.detail.replace(/^\/workspace\//, "");
        }
      } else {
        steps.push({
          id: `tool_fin:${event.seq}`,
          seq: event.seq,
          kind: "tool_finished",
          toolName: event.tool_name,
          stage: event.stage,
          actor: event.actor,
          label: eventLabel(event),
          detail: event.detail.replace(/^\/workspace\//, ""),
          status: failed ? "error" : "done",
          researchSteps: [],
        });
      }
      continue;
    }

    if (event.kind === "model_started") {
      // Inside a workflow stage, the active stage_started row already represents execution;
      // skip noisy intermediate model_started rows.
      if (event.stage) continue;
      const prev = steps.at(-1);
      if (prev?.kind === "model_started") {
        prev.seq = event.seq;
        continue;
      }
      steps.push({
        id: `model:${event.seq}`,
        seq: event.seq,
        kind: "model_started",
        toolName: "",
        stage: "",
        actor: "",
        label: "正在请求模型，等待响应",
        detail: "",
        status: turnRunning ? "running" : "done",
        researchSteps: [],
      });
      continue;
    }

    if (event.kind === "turn_finished") {
      for (const step of steps) {
        if (step.status === "running") {
          step.status = event.status === "failed" ? "error" : "done";
        }
      }
      continue;
    }

    const prevModel = steps.at(-1);
    if (prevModel?.kind === "model_started" && prevModel.status === "running") {
      prevModel.status = "done";
    }
    const status: StepStatus = event.success === false
      ? "error"
      : event.kind === "book_saved" || event.kind === "user_input_requested" || !turnRunning
        ? "done"
        : event.kind === "book_validating" || event.kind === "book_saving" || event.kind === "sandbox_preparing"
          ? "running"
          : "done";

    if (event.kind === "book_saved") {
      for (const s of steps) {
        if ((s.kind === "book_validating" || s.kind === "book_saving") && s.status === "running") {
          s.status = "done";
        }
      }
    }

    steps.push({
      id: `ev:${event.seq}`,
      seq: event.seq,
      kind: event.kind,
      toolName: event.tool_name,
      stage: event.stage,
      actor: event.actor,
      label: eventLabel(event),
      detail: event.detail.replace(/^\/workspace\//, ""),
      status,
      researchSteps: [],
    });
  }

  if (!turnRunning) {
    for (const step of steps) {
      if (step.status === "running") step.status = "done";
    }
  }
  return steps;
}

function groupByStage(steps: TimelineStep[]): StageGroup[] {
  const groups: StageGroup[] = [];
  const byStage = new Map<string, StageGroup>();

  for (const step of steps) {
    const stageKey = step.stage || "general";
    let group = byStage.get(stageKey);
    if (!group) {
      group = {
        key: stageKey,
        stage: step.stage,
        title: step.stage ? stageTitle(step.stage) : "执行与发布",
        status: "done",
        steps: [],
      };
      byStage.set(stageKey, group);
      groups.push(group);
    }
    group.steps.push(step);
  }

  for (const group of groups) {
    if (group.steps.some((s) => s.status === "error")) {
      group.status = "error";
    } else if (group.steps.some((s) => s.status === "running")) {
      group.status = "running";
    } else {
      group.status = "done";
    }
  }
  return groups;
}

function StepIcon({ step }: { step: TimelineStep }) {
  if (step.status === "running") return <LoaderCircle size={13} className="execution-spinner" aria-hidden="true" />;
  if (step.status === "error") return <CircleAlert size={13} aria-hidden="true" />;
  if (step.toolName === "publish_book" || step.kind === "book_saved" || step.kind === "book_validating" || step.kind === "book_saving") {
    return <BookCheck size={13} aria-hidden="true" />;
  }
  if (step.toolName === "image_search") return <Image size={13} aria-hidden="true" />;
  if (step.toolName === "inspect_image" || step.toolName === "inspect_local_render" || step.toolName === "inspect_render_image") {
    return <Eye size={13} aria-hidden="true" />;
  }
  if (step.toolName === "web_search" || step.toolName === "web_fetch") return <Globe size={13} aria-hidden="true" />;
  if (step.toolName === "exec") return <Terminal size={13} aria-hidden="true" />;
  if (step.toolName.includes("file") || step.toolName === "list_dir") return <FileText size={13} aria-hidden="true" />;
  if (step.kind === "model_started") return <Cpu size={13} aria-hidden="true" />;
  if (step.kind === "tool_started" || step.kind === "tool_finished") return <Wrench size={13} aria-hidden="true" />;
  return <Check size={13} aria-hidden="true" />;
}

function StageStatusIcon({ status }: { status: StepStatus }) {
  if (status === "running") return <LoaderCircle size={13} className="execution-spinner" aria-hidden="true" />;
  if (status === "error") return <CircleAlert size={13} aria-hidden="true" />;
  return <Check size={13} aria-hidden="true" />;
}

export function ExecutionProgress({ starting, turn, events, connected }: {
  starting: boolean; turn: Turn | null; events: TurnEvent[]; connected: boolean;
}) {
  const [now, setNow] = useState(Date.now);
  const [expanded, setExpanded] = useState(true);
  const [stageToggles, setStageToggles] = useState<Record<string, boolean>>({});
  const running = starting || turn?.status === "running";

  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);

  useEffect(() => {
    if (starting) {
      setExpanded(true);
      setStageToggles({});
    }
  }, [starting]);

  const timeline = useMemo(() => buildTimeline(events, running), [events, running]);
  const hasWorkflowStages = useMemo(() => timeline.some((step) => Boolean(step.stage)), [timeline]);
  const stageGroups = useMemo(
    () => (hasWorkflowStages ? groupByStage(timeline) : []),
    [hasWorkflowStages, timeline],
  );

  if (!starting && !turn && !events.length) return null;

  const latest = events.at(-1);
  const latestStage = [...events].reverse().find((event) => event.kind !== "message");
  const fallback = turn?.status === "completed"
    ? "本次执行已完成"
    : turn?.status === "failed"
      ? "执行失败"
      : turn?.status === "cancelled"
        ? "执行已停止"
        : turn?.status === "waiting"
          ? "等待你的回答"
          : "正在连接执行进度…";
  const phase = starting ? "正在提交请求…" : !running ? fallback : latestStage ? eventLabel(latestStage) : fallback;
  const lastTime = latest?.occurred_at ? Date.parse(latest.occurred_at) : latest?.received_at;
  const elapsed = lastTime && Number.isFinite(lastTime) ? Math.max(0, Math.floor((now - lastTime) / 1000)) : 0;

  const cardStatus: StepStatus = running ? "running" : turn?.status === "failed" ? "error" : "done";
  const countLabel = hasWorkflowStages
    ? `${stageGroups.length} 阶段`
    : `${timeline.length} 步`;

  return (
    <section className={`execution-progress is-${cardStatus}`} aria-label="执行进度">
      <button
        type="button"
        className="execution-header-toggle"
        aria-expanded={expanded}
        onClick={() => setExpanded((value) => !value)}
      >
        <span className="execution-phase" role="status">
          {running
            ? <LoaderCircle size={14} className="execution-spinner" aria-hidden="true" />
            : turn?.status === "failed"
              ? <CircleAlert size={14} aria-hidden="true" />
              : <Check size={14} aria-hidden="true" />}
          <strong>{phase}</strong>
        </span>
        <span className="execution-header-meta">
          {running && latest && <span className="execution-elapsed">{elapsed}s</span>}
          {timeline.length > 0 && <span className="execution-count">{countLabel}</span>}
          {expanded ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
        </span>
      </button>

      {running && !connected && (
        <p className="execution-clock">正在重连进度流，任务仍在后台执行…</p>
      )}
      {running && elapsed >= 30 && (
        <p className="execution-wait">暂未收到新的进度，当前操作仍在等待结果。可以停止执行或核对状态。</p>
      )}

      {expanded && timeline.length > 0 && (
        hasWorkflowStages ? (
          <div className="stage-groups">
            {stageGroups.map((group) => {
              const defaultOpen = group.status === "running" || group.status === "error" || !running;
              const isOpen = stageToggles[group.key] ?? defaultOpen;
              const doneCount = group.steps.filter((s) => s.status === "done").length;
              const metaText = group.status === "running"
                ? `${doneCount}/${group.steps.length} 进行中`
                : group.status === "error"
                  ? "有异常"
                  : `${group.steps.length} 项已完成`;
              return (
                <div key={group.key} className={`stage-group is-${group.status}`}>
                  <button
                    type="button"
                    className="stage-group-header"
                    aria-expanded={isOpen}
                    onClick={() => setStageToggles((prev) => ({ ...prev, [group.key]: !isOpen }))}
                  >
                    <span className="stage-group-title">
                      <span className="stage-group-icon"><StageStatusIcon status={group.status} /></span>
                      <span>{group.title}</span>
                    </span>
                    <span className="stage-group-meta">
                      <span>{metaText}</span>
                      {isOpen ? <ChevronDown size={13} aria-hidden="true" /> : <ChevronRight size={13} aria-hidden="true" />}
                    </span>
                  </button>
                  {isOpen && (
                    <ol className="turn-timeline stage-group-body">
                      {group.steps.map((step) => (
                        <li key={step.id} className={`turn-step is-${step.status}`}>
                          <span className="turn-step-icon">
                            <StepIcon step={step} />
                          </span>
                          <div className="turn-step-content">
                            <span className="turn-step-title">{step.label}</span>
                            {step.todos && <TodoChange todos={step.todos} previous={step.previous} />}
                            {step.detail && <code className="turn-step-detail">{step.detail}</code>}
                          </div>
                        </li>
                      ))}
                    </ol>
                  )}
                </div>
              );
            })}
          </div>
        ) : (
          <ol className="turn-timeline">
            {timeline.map((step) => (
              <li key={step.id} className={`turn-step is-${step.status}`}>
                <span className="turn-step-icon">
                  <StepIcon step={step} />
                </span>
                <div className="turn-step-content">
                  <span className="turn-step-title">{step.label}</span>
                  {step.todos && <TodoChange todos={step.todos} previous={step.previous} />}
                  {step.detail && <code className="turn-step-detail">{step.detail}</code>}
                </div>
              </li>
            ))}
          </ol>
        )
      )}
    </section>
  );
}
