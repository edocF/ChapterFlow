import { ArrowRight, Check, Circle, CircleDot } from "lucide-react";
import type { RoadmapNode } from "../app/sample-data";

export function ProgressPage({ roadmap }: { roadmap: RoadmapNode[] }) {
  return (
    <div className="progress-page">
      <header>
        <span className="page-kicker">学习任务进度</span>
        <h1>学习路线</h1>
        <p>内容覆盖和你的掌握状态分别记录；读过一章不代表已经掌握。</p>
      </header>

      <div className="roadmap-detail-list">
        {roadmap.map((node, index) => {
          const Icon = node.masteryStatus === "已验证掌握" ? Check : node.current ? CircleDot : Circle;
          return (
            <article key={node.id} className={node.current ? "roadmap-detail is-current" : "roadmap-detail"}>
              <div className="roadmap-node-icon"><Icon size={17} aria-hidden="true" /></div>
              <div className="roadmap-node-main">
                <span className="node-index">{String(index + 1).padStart(2, "0")}</span>
                <h2>{node.title}</h2>
                <p>{node.description}</p>
                <div className="dual-status">
                  <div><span>内容状态</span><strong className="status-value">{node.contentStatus}</strong></div>
                  <div><span>用户状态</span><strong className="status-value">{node.masteryStatus}</strong></div>
                </div>
                <p className="evidence-note">{node.evidence}</p>
              </div>
            </article>
          );
        })}
      </div>

      <aside className="next-decision">
        <span className="page-kicker">Agent 决策</span>
        <h2>下一章为什么这样安排</h2>
        <p>你已经能识别明显例子，但在同一情境中同时出现价格和外部条件变化时还缺少稳定证据。下一章会减少新概念，增加对比和迁移练习。</p>
        <span>下一步：推演复合变化 <ArrowRight size={15} aria-hidden="true" /></span>
      </aside>
    </div>
  );
}
