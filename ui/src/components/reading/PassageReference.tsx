import { useState } from "react";
import type { PassageRef } from "../../reading/types";

export function PassageReference({
  reference,
  onRemove,
  compact = false,
}: {
  reference: PassageRef;
  onRemove?: () => void;
  compact?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);

  if (compact) {
    return (
      <div className="reference-chip">
        <span>{reference.kind === "question" ? "题目" : reference.kind === "code" ? "代码" : "原文"} · {reference.label}</span>
        {onRemove && <button type="button" onClick={onRemove} aria-label="移除引用">移除</button>}
      </div>
    );
  }

  return (
    <div className={expanded ? "reference-card is-open" : "reference-card"}>
      <div className="reference-card-top">
        <span>{reference.kind === "question" ? "题目" : reference.kind === "code" ? "代码" : "原文"} · {reference.label}</span>
        <span>第 {reference.chapterVersion} 版</span>
      </div>
      <p>{reference.excerpt}</p>
      <div className="reference-card-actions">
        <button type="button" onClick={() => setExpanded((value) => !value)}>{expanded ? "收起" : "展开"}</button>
        {onRemove && <button type="button" onClick={onRemove} aria-label="移除引用">移除</button>}
      </div>
    </div>
  );
}
