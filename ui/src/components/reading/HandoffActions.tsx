import { useState } from "react";
import { useReadingSession } from "../../reading/ReadingSession";

const QUICK_EDITS = ["太简单了", "换个例子", "多给代码", "每章短一点"];

export function HandoffActions() {
  const { handoff, generateNext, openReadyChapter, feedbackItems, preferences, reviseProposal } = useReadingSession();
  const [revision, setRevision] = useState("");
  if (handoff.phase === "idle") return null;
  const noted = feedbackItems.filter((item) => item.status === "recorded" || item.status === "used" || item.status === "failed");

  return (
    <div className="handoff-actions">
      {handoff.phase === "organizing" && <p>正在整理本章反馈</p>}
      {handoff.phase === "decided" && (
        <>
          <h3>下一章打算这样写</h3>
          <p>{handoff.reason}</p>
          <ol className="proposal-outline">
            {(handoff.outline.length > 0 ? handoff.outline : [handoff.action]).map((line, index) => (
              <li key={`${index}-${line}`}>{line}</li>
            ))}
          </ol>
          {preferences.length > 0 && <p>会一起考虑：{preferences.join("、")}</p>}
          <div className="proposal-edits quick-prompts">
            {QUICK_EDITS.map((label) => (
              <button key={label} type="button" onClick={() => reviseProposal(label)}>{label}</button>
            ))}
          </div>
          <form
            className="proposal-revise"
            onSubmit={(event) => {
              event.preventDefault();
              reviseProposal(revision);
              setRevision("");
            }}
          >
            <label>
              还想怎么改
              <input value={revision} placeholder="例如：用咖啡店的例子" onChange={(event) => setRevision(event.target.value)} />
            </label>
            <button type="submit" disabled={!revision.trim()}>改一下</button>
          </form>
          <button type="button" className="primary-button" onClick={generateNext}>开始写</button>
        </>
      )}
      {handoff.phase === "generating" && (
        <>
          <p>{handoff.stage}</p>
          <button type="button" className="primary-button" disabled>正在写下一章</button>
        </>
      )}
      {handoff.phase === "ready" && (
        <>
          <p>{handoff.reason}</p>
          <button type="button" className="primary-button" onClick={openReadyChapter}>打开第 {handoff.chapterNumber} 章</button>
        </>
      )}
      {noted.length > 0 && (
        <>
          <p>会带上这些留言</p>
          <ul className="confirmed-feedback">
            {noted.map((item) => (
              <li key={item.id}>
                {item.body}
                <span>{item.status === "used" && item.usedInChapter ? `已用于第 ${item.usedInChapter} 章` : item.status === "failed" ? "发送失败" : "已记录"}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
