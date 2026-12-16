// Adapted from DeepSeek Harness TodoPanel and todo-diff-model (MIT, LICENSE.deepseek-harness).
import { useState } from "react";
import { ChevronDown, ChevronUp, ListChecks } from "lucide-react";
import type { Turn } from "../../services/turn-client";

type Todos = NonNullable<Turn["todos"]>;
const labels = { completed: "已完成", in_progress: "进行中", pending: "待办" };

export function TodoPanel({ todos }: { todos: Todos }) {
  const [collapsed, setCollapsed] = useState(true);
  if (!todos.length) return null;
  const done = todos.filter(item => item.status === "completed").length;
  const active = todos.filter(item => item.status === "in_progress").length;
  const pending = todos.length - done - active;
  const progress = [
    done && `${done} 已完成`, active && `${active} 进行中`, pending && `${pending} 待办`,
  ].filter(Boolean).join(" · ");
  return (
    <section className="turn-plan" aria-label="待办事项">
      <button type="button" aria-expanded={!collapsed} onClick={() => setCollapsed(value => !value)}>
        <ListChecks size={16} aria-hidden />
        <strong>待办事项</strong>
        <span>{progress}</span>
        {collapsed ? <ChevronUp size={15} aria-hidden /> : <ChevronDown size={15} aria-hidden />}
      </button>
      {!collapsed && (
        <ul>
          {todos.map(item => (
            <li key={item.content} data-status={item.status}>
              <span role="img" aria-label={labels[item.status]} />
              <span title={item.content}>{item.content}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function TodoChange({ todos, previous }: { todos: Todos; previous?: Todos }) {
  const active = todos.filter(t => t.status === "in_progress");
  const done = todos.filter(t => t.status === "completed").length;
  const old = new Map(previous?.map(t => [t.content, t.status]));
  const names = new Set(todos.map(t => t.content));
  const retained = previous?.filter(t => names.has(t.content)) ?? [];
  const changes: string[] = [];
  const unchanged: string[] = [];
  let index = 0, added = 0, updated = 0;
  for (const { content, status } of todos) {
    const before = old.get(content);
    old.delete(content);
    if (!before) {
      added++;
      changes.push(`${previous ? "新增 · " : ""}${labels[status]} · ${content}`);
    } else {
      const moved = retained[index++]?.content !== content;
      if (status !== before || moved) {
        updated++;
        changes.push(`${status !== before ? labels[before] + " → " + labels[status] : "已移动"} · ${content}`);
      } else unchanged.push(content);
    }
  }
  for (const content of old.keys()) changes.push(`移除 · ${content}`);
  const summary = previous && ([added && `新增 ${added}`, updated && `更新 ${updated}`, old.size && `移除 ${old.size}`]
    .filter(Boolean).join(" · ") || "无变化");
  return (
    <details className="todo-change">
      <summary>
        <span>已完成 {done}/{todos.length}{active.length ? ` · ${active[0].content}` : ""}</span>
        {summary && <small>{summary}</small>}
        {active.length > 1 && <b>+{active.length - 1}</b>}
      </summary>
      {!previous && <div>缺少上次清单，显示本次内容</div>}
      {changes.map(change => <div key={change}>{change}</div>)}
      {unchanged.length > 0 && <details><summary>未变更 {unchanged.length} 项</summary>
        {unchanged.map(content => <div key={content}>{content}</div>)}</details>}
    </details>
  );
}
