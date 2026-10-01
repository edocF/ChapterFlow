import { BookOpen, Circle, CircleDot, ListTree, Pause, Plus, Send, Sparkles } from "lucide-react";
import { useCallback, useState, type FormEvent } from "react";
import type { LearningEventDraft } from "../chapter/LearningRuntime";
import { ResumeBanner } from "../components/system/ResumeBanner";
import { SaveState } from "../components/system/SaveState";
import {
  createLearningEvent,
  isChapterLearningEventType,
  isInteractionLearningEventType,
} from "../events/learning-events";
import { eventStore } from "../events/event-store";
import { ChapterPage } from "../pages/ChapterPage";
import { CreateTaskPage } from "../pages/CreateTaskPage";
import { ProgressPage } from "../pages/ProgressPage";
import { AppShell } from "./AppShell";
import { sampleAssessment, sampleChapter, sampleRoadmap } from "./sample-data";

export function App() {
  const [view, setView] = useState<"chapter" | "progress" | "create">("chapter");
  const [evidenceCount, setEvidenceCount] = useState(0);
  const [paused, setPaused] = useState(false);
  const [message, setMessage] = useState("");
  const [messageNote, setMessageNote] = useState("");

  const recordEvent = useCallback((draft: LearningEventDraft) => {
    if (isInteractionLearningEventType(draft.type)) {
      eventStore.append(createLearningEvent({
        type: draft.type,
        chapterId: draft.chapter_id,
        chapterVersion: draft.chapter_version,
        interactionId: draft.interaction_id,
        attempt: draft.attempt,
        payload: draft.payload,
      }));
    } else if (isChapterLearningEventType(draft.type)) {
      eventStore.append(createLearningEvent({
        type: draft.type,
        chapterId: draft.chapter_id,
        chapterVersion: draft.chapter_version,
        payload: draft.payload,
      }));
    } else {
      return;
    }
    setEvidenceCount((count) => count + 1);
  }, []);

  const submitMessage = (event: FormEvent) => {
    event.preventDefault();
    if (!message.trim()) return;
    setMessage("");
    setMessageNote("反馈已保留在本页，接入 Python 后端后会交给 Agent 处理。");
  };

  if (view === "create") {
    return <CreateTaskPage onBack={() => setView("chapter")} onStart={() => setView("chapter")} />;
  }

  const onProgressPage = view === "progress";

  return (
    <AppShell
      title="需求曲线 · 第 2 章"
      left={
        <nav className="roadmap-rail" aria-label="当前学习路线">
          <div className="rail-heading">
            <p className="eyebrow">学习路线</p>
            <strong>理解市场如何变化</strong>
            <span>第 2 / 4 个能力节点</span>
          </div>
          <ol className="roadmap-list">
            {sampleRoadmap.map((node, index) => (
              <li key={node.id} className={node.current ? "is-current" : ""}>
                <span className="roadmap-marker" aria-hidden="true">
                  {node.current ? <CircleDot size={15} /> : <Circle size={14} />}
                </span>
                <div>
                  <small>{String(index + 1).padStart(2, "0")}</small>
                  <strong>{node.title}</strong>
                  <span>{node.masteryStatus}</span>
                </div>
              </li>
            ))}
          </ol>
          <div className="rail-actions">
            <button type="button" onClick={() => setView(onProgressPage ? "chapter" : "progress")}>
              {onProgressPage ? <BookOpen size={15} /> : <ListTree size={15} />}
              {onProgressPage ? "返回当前章节" : "查看学习进度"}
            </button>
            <button type="button" onClick={() => setView("create")}><Plus size={15} />创建新学习任务</button>
          </div>
        </nav>
      }
      main={
        onProgressPage ? <ProgressPage roadmap={sampleRoadmap} /> : (
          <>
            {paused && <ResumeBanner onDismiss={() => setPaused(false)} />}
            <ChapterPage chapter={sampleChapter} assessment={sampleAssessment} onEvent={recordEvent} />
          </>
        )
      }
      right={
        <div className="context-rail">
          <section>
            <p className="eyebrow">本章目标</p>
            <h2>判断变化发生在哪里</h2>
            <p>面对新情境，区分沿需求曲线移动与曲线本身移动。</p>
          </section>
          <section className="evidence-card">
            <div><Sparkles size={16} aria-hidden="true" /><strong>学习证据</strong></div>
            <p>已记录 {evidenceCount} 条学习证据</p>
            <span>作答、提示和信心反馈会帮助 Agent 调整下一章。</span>
          </section>
          <section>
            <p className="eyebrow">连续性</p>
            <p>上一章已经建立价格、数量、需求和供给的基础语言。</p>
          </section>
          <div className="context-footer">
            <SaveState status="saved" />
            <button type="button" className="pause-button" onClick={() => setPaused(true)}><Pause size={15} />今天先到这里</button>
          </div>
        </div>
      }
      composer={
        <form className="composer" onSubmit={submitMessage}>
          <label className="sr-only" htmlFor="agent-message">向 Agent 提问或反馈当前章节</label>
          <textarea id="agent-message" rows={1} value={message} onChange={(event) => setMessage(event.target.value)} placeholder="向 Agent 提问或反馈当前章节……" />
          {messageNote && <span className="composer-note" role="status">{messageNote}</span>}
          <button type="submit" className="send-button" aria-label="发送">
            <Send size={17} aria-hidden="true" />
          </button>
        </form>
      }
    />
  );
}
