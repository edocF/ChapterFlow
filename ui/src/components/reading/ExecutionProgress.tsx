import { useEffect, useMemo, useState } from "react";
import {
  ArrowLeft,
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
  Search,
  Sparkles,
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
  todo_write: "更新计划",
  read_folded_result: "查阅先前的工具结果",
  deep_search: "深度研究",
  publish_book: "发布书本",
};

type StepStatus = "running" | "done" | "error";

type TimelineStep = {
  id: string;
  seq: number;
  kind: TurnEvent["kind"];
  toolName: string;
  label: string;
  detail: string;
  status: StepStatus;
  researchSteps: TurnEvent[];
  todos?: NonNullable<Turn["todos"]>;
  previous?: NonNullable<Turn["todos"]>;
};

function toolLabel(name: string): string {
  return tools[name] ?? `调用 ${name}`;
}

function eventLabel(event: TurnEvent): string {
  switch (event.kind) {
    case "turn_started": return "请求已接收";
    case "todo/write": return "计划已更新";
    case "model_started": return "正在请求模型，等待响应";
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
  let latestResearch: TimelineStep | null = null;

  let previous: NonNullable<Turn["todos"]> | undefined = events[0]?.seq === 0 ? [] : undefined;
  for (const event of events) {
    if (event.kind === "message" || event.kind === "turn_started") continue;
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

    if (event.kind === "research_step") {
      const target = (event.parent_call_id && toolById.get(event.parent_call_id)) || latestResearch;
      if (target) {
        target.researchSteps.push(event);
      } else {
        // Fallback if research_step arrived without a preceding tool_started
        const synthetic: TimelineStep = {
          id: `research:${event.parent_call_id || event.seq}`,
          seq: event.seq,
          kind: "tool_started",
          toolName: "deep_search",
          label: "深度研究",
          detail: "",
          status: turnRunning ? "running" : "done",
          researchSteps: [event],
        };
        steps.push(synthetic);
        if (event.parent_call_id) toolById.set(event.parent_call_id, synthetic);
        latestResearch = synthetic;
      }
      continue;
    }

    if (event.kind === "tool_started") {
      const step: TimelineStep = {
        id: event.tool_call_id || `tool:${event.seq}`,
        seq: event.seq,
        kind: "tool_started",
        toolName: event.tool_name,
        label: toolLabel(event.tool_name),
        detail: event.detail.replace(/^\/workspace\//, ""),
        status: "running",
        researchSteps: [],
      };
      steps.push(step);
      if (event.tool_call_id) toolById.set(event.tool_call_id, step);
      if (event.tool_name === "deep_search") latestResearch = step;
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
          label: eventLabel(event),
          detail: event.detail.replace(/^\/workspace\//, ""),
          status: failed ? "error" : "done",
          researchSteps: [],
        });
      }
      continue;
    }

    if (event.kind === "model_started") {
      // Collapse consecutive model_started nodes; mark previous model step done when replaced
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

function StepIcon({ step }: { step: TimelineStep }) {
  if (step.status === "running") return <LoaderCircle size={13} className="execution-spinner" aria-hidden="true" />;
  if (step.status === "error") return <CircleAlert size={13} aria-hidden="true" />;
  if (step.toolName === "deep_search") return <Search size={13} aria-hidden="true" />;
  if (step.toolName === "publish_book" || step.kind === "book_saved" || step.kind === "book_validating" || step.kind === "book_saving") {
    return <BookCheck size={13} aria-hidden="true" />;
  }
  if (step.toolName === "image_search") return <Image size={13} aria-hidden="true" />;
  if (step.toolName === "inspect_image") return <Eye size={13} aria-hidden="true" />;
  if (step.toolName === "web_search" || step.toolName === "web_fetch") return <Globe size={13} aria-hidden="true" />;
  if (step.toolName === "exec") return <Terminal size={13} aria-hidden="true" />;
  if (step.toolName.includes("file") || step.toolName === "list_dir") return <FileText size={13} aria-hidden="true" />;
  if (step.kind === "model_started") return <Cpu size={13} aria-hidden="true" />;
  if (step.kind === "tool_started" || step.kind === "tool_finished") return <Wrench size={13} aria-hidden="true" />;
  return <Check size={13} aria-hidden="true" />;
}

function ResearchTraceView({
  step,
  onBack,
}: {
  step: TimelineStep;
  onBack: () => void;
}) {
  const planning = step.researchSteps.filter(
    (item) => item.stage === "brief" || item.stage === "supervisor_think" || item.stage === "supervisor_plan",
  );
  const packing = step.researchSteps.filter((item) => item.stage === "verify_pack" || item.stage === "write_report");

  // Group worker events by actor in arrival order
  const workerGroups: Array<{ actor: string; items: TurnEvent[] }> = [];
  const workerMap = new Map<string, TurnEvent[]>();
  for (const item of step.researchSteps) {
    if (
      item.stage === "brief"
      || item.stage === "supervisor_think"
      || item.stage === "supervisor_plan"
      || item.stage === "verify_pack"
      || item.stage === "write_report"
    ) {
      continue;
    }
    const actor = item.actor || "研究员";
    let list = workerMap.get(actor);
    if (!list) {
      list = [];
      workerMap.set(actor, list);
      workerGroups.push({ actor, items: list });
    }
    list.push(item);
  }

  return (
    <div className="research-trace-view" aria-label="深度研究内部过程">
      <div className="research-trace-bar">
        <button type="button" className="research-trace-back" onClick={onBack}>
          <ArrowLeft size={13} aria-hidden="true" />
          <span>返回执行流程</span>
        </button>
        <span className={`turn-status-pill is-${step.status}`}>
          {step.status === "running" ? "进行中" : step.status === "error" ? "异常" : "已完成"}
        </span>
      </div>
      {step.detail && <p className="research-trace-topic">{step.detail}</p>}

      {!step.researchSteps.length ? (
        <div className="research-trace-empty">
          {step.status === "running" ? (
            <>
              <LoaderCircle size={14} className="execution-spinner" aria-hidden="true" />
              <span>正在启动深度研究子图…</span>
            </>
          ) : (
            <span>本次深度研究未记录子步骤细节。</span>
          )}
        </div>
      ) : (
        <div className="research-trace-body">
          {planning.length > 0 && (
            <div className="research-trace-group">
              <div className="research-trace-group-title">
                <Sparkles size={12} aria-hidden="true" />
                <span>规划与主管调度</span>
              </div>
              <ul className="research-trace-list">
                {planning.map((item) => (
                  <li key={item.seq} className={item.success === false ? "is-error" : ""}>
                    <div className="research-trace-row">
                      {item.actor && <span className="research-actor-tag">{item.actor}</span>}
                      <span>{item.text}</span>
                    </div>
                    {item.detail && <p className="research-trace-detail">{item.detail}</p>}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {workerGroups.length > 0 && (
            <div className="research-trace-group">
              <div className="research-trace-group-title">
                <Globe size={12} aria-hidden="true" />
                <span>并行研究员轨迹</span>
              </div>
              <div className="research-workers-grid">
                {workerGroups.map((group) => {
                  const finished = group.items.find((i) => i.stage === "worker_finished");
                  const workerStatus: StepStatus = finished
                    ? finished.success === false
                      ? "error"
                      : "done"
                    : step.status === "running"
                      ? "running"
                      : "done";
                  return (
                    <section key={group.actor} className={`research-worker-card is-${workerStatus}`}>
                      <header className="research-worker-header">
                        <strong>{group.actor}</strong>
                        <span className={`turn-status-pill is-${workerStatus}`}>
                          {workerStatus === "running" ? "调研中" : workerStatus === "error" ? "失败" : "完成"}
                        </span>
                      </header>
                      <ul className="research-trace-list">
                        {group.items.map((item) => (
                          <li key={item.seq} className={item.success === false ? "is-error" : ""}>
                            <div className="research-trace-row">
                              <span>{item.text}</span>
                            </div>
                            {item.detail && <p className="research-trace-detail">{item.detail}</p>}
                          </li>
                        ))}
                      </ul>
                    </section>
                  );
                })}
              </div>
            </div>
          )}

          {packing.length > 0 && (
            <div className="research-trace-group">
              <div className="research-trace-group-title">
                <BookCheck size={12} aria-hidden="true" />
                <span>核验与研究报告</span>
              </div>
              <ul className="research-trace-list">
                {packing.map((item) => (
                  <li key={item.seq} className={item.success === false ? "is-error" : ""}>
                    <div className="research-trace-row">
                      <span>{item.text}</span>
                    </div>
                    {item.detail && <p className="research-trace-detail">{item.detail}</p>}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function ExecutionProgress({ starting, turn, events, connected }: {
  starting: boolean; turn: Turn | null; events: TurnEvent[]; connected: boolean;
}) {
  const [now, setNow] = useState(Date.now);
  const [expanded, setExpanded] = useState(true);
  const [selectedResearchId, setSelectedResearchId] = useState<string | null>(null);
  const running = starting || turn?.status === "running";

  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);

  // Reset drill-in selection when starting a fresh turn
  useEffect(() => {
    if (starting) {
      setSelectedResearchId(null);
      setExpanded(true);
    }
  }, [starting]);

  const timeline = useMemo(() => buildTimeline(events, running), [events, running]);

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

  const selectedResearch = selectedResearchId
    ? timeline.find((step) => step.id === selectedResearchId) ?? null
    : null;

  const cardStatus: StepStatus = running ? "running" : turn?.status === "failed" ? "error" : "done";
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
          {timeline.length > 0 && <span className="execution-count">{timeline.length} 步</span>}
          {expanded ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
        </span>
      </button>

      {running && !connected && (
        <p className="execution-clock">正在重连进度流，任务仍在后台执行…</p>
      )}
      {running && elapsed >= 30 && (
        <p className="execution-wait">暂未收到新的进度，当前操作仍在等待结果。可以停止执行或核对状态。</p>
      )}

      {expanded && (
        selectedResearch ? (
          <ResearchTraceView step={selectedResearch} onBack={() => setSelectedResearchId(null)} />
        ) : timeline.length > 0 ? (
          <ol className="turn-timeline">
            {timeline.map((step) => (
              <li key={step.id} className={`turn-step is-${step.status}`}>
                <span className="turn-step-icon">
                  <StepIcon step={step} />
                </span>
                {step.toolName === "deep_search" ? (
                  <button
                    type="button"
                    className="turn-step-drill"
                    onClick={() => setSelectedResearchId(step.id)}
                  >
                    <span className="turn-step-drill-main">
                      <span className="turn-step-title">{step.label}</span>
                      {step.detail && <span className="turn-step-sub">{step.detail}</span>}
                    </span>
                    <span className="turn-step-drill-action">
                      <span>
                        {step.researchSteps.length > 0
                          ? `内部 ${step.researchSteps.length} 步`
                          : "查看内部过程"}
                      </span>
                      <ChevronRight size={13} aria-hidden="true" />
                    </span>
                  </button>
                ) : (
                  <div className="turn-step-content">
                    <span className="turn-step-title">{step.label}</span>
                    {step.todos && <TodoChange todos={step.todos} previous={step.previous} />}
                    {step.detail && <code className="turn-step-detail">{step.detail}</code>}
                  </div>
                )}
              </li>
            ))}
          </ol>
        ) : null
      )}
    </section>
  );
}
