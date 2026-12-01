import { useEffect, useRef, useState } from "react";
import { useShellControls } from "../../app/AppShell";
import { locateInChapter } from "../../reading/locate";
import { useReadingSession } from "../../reading/ReadingSession";
import type { CompanionMessage } from "../../reading/types";
import { PassageReference } from "./PassageReference";
import { SafeMarkdown } from "./SafeMarkdown";

function earlierQuestion(messages: CompanionMessage[], index: number) {
  for (let cursor = index; cursor >= 0; cursor -= 1) {
    if (messages[cursor]?.role === "user") return messages[cursor];
  }
  return null;
}

function statusLabel(message: CompanionMessage) {
  if (message.pendingRetry) return "待发送，可重试";
  if (message.status === "sending") return "发送中";
  if (message.status === "failed") return "发送失败，可重试";
  if (message.status === "interrupted") return "回复中断，可重试";
  return "";
}

export function CompanionPanel() {
  const session = useReadingSession();
  const shell = useShellControls();
  const [locateNotes, setLocateNotes] = useState<Record<string, string>>({});
  const [hasNew, setHasNew] = useState(false);
  const pinned = useRef(true);
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const node = listRef.current?.closest(".agent-panel");
    if (!(node instanceof HTMLElement)) return undefined;
    const onScroll = () => {
      const nearBottom = node.scrollHeight - node.scrollTop - node.clientHeight < 48;
      pinned.current = nearBottom;
      if (nearBottom) setHasNew(false);
    };
    node.addEventListener("scroll", onScroll);
    return () => node.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    const node = listRef.current?.closest(".agent-panel");
    if (!(node instanceof HTMLElement)) return;
    if (pinned.current) {
      node.scrollTop = node.scrollHeight;
      setHasNew(false);
      return;
    }
    if (session.messages.length > 0) setHasNew(true);
  }, [session.messages]);

  const locate = (message: CompanionMessage) => {
    const elementId = message.anchor?.elementId;
    const excerpt = message.reference?.excerpt ?? message.anchor?.label ?? "";
    const found = locateInChapter(elementId, excerpt);
    setLocateNotes((notes) => ({
      ...notes,
      [message.id]: found ? "" : "原文暂不可定位",
    }));
    if (found && window.innerWidth < 1280) shell?.closeRight();
  };

  return (
    <div className="companion-panel" ref={listRef}>
      <header className="panel-heading">
        <p className="eyebrow">陪读</p>
        <h2>正在陪读第 {session.chapterNumber} 章</h2>
        <p>{session.chapterTitle} · 版本 {session.chapterVersion}</p>
        {session.sending && session.stopCompanion && (
          <button type="button" onClick={session.stopCompanion}>停止回复</button>
        )}
      </header>

      {session.messages.length === 0 && (
        <div className="empty-thread">
          <p>读到不明白的地方，可以选中原文问我。想改写法，就在同一处给作者留言。</p>
          <div className="quick-prompts">
            <button type="button" disabled={session.sending} onClick={() => session.sendCompanion("换个例子解释")}>换个例子解释</button>
            <button type="button" disabled={session.sending} onClick={() => session.sendCompanion("帮我理解这段代码")}>帮我理解这段代码</button>
          </div>
        </div>
      )}

      <div className="message-list" role="log" aria-label="陪读记录">
        {session.messages.map((message, index) => {
          const label = statusLabel(message);
          const previous = earlierQuestion(session.messages, index);
          return (
            <article key={message.id} className={message.role === "user" ? "agent-message is-user" : "agent-message"}>
              <span className="message-role">{message.role === "user" ? "你" : "陪读"}</span>
              {message.reference && <PassageReference reference={message.reference} />}
              {message.role === "companion" ? <SafeMarkdown content={message.text} /> : <p>{message.text}</p>}
              {label && <p className="message-status">{label}</p>}
              {locateNotes[message.id] && <p className="message-status">{locateNotes[message.id]}</p>}
              <div className="message-actions">
                {(message.status === "failed" || message.pendingRetry) && message.role === "user" && (
                  <button type="button" onClick={() => session.retryCompanion(message.submissionId)}>重试</button>
                )}
                {message.status === "interrupted" && (
                  <button type="button" onClick={() => session.retryCompanion(message.submissionId)}>重试</button>
                )}
                {message.role === "companion" && message.anchor && (
                  <button type="button" onClick={() => locate(message)}>回到原文</button>
                )}
                {message.role === "companion" && message.status === "complete" && (
                  <button
                    type="button"
                    onClick={() => {
                      session.openNote({
                        elementId: message.anchor?.elementId ?? previous?.reference?.elementId,
                        label: message.anchor?.label ?? previous?.reference?.label ?? "当前章节",
                        excerpt: previous?.reference?.excerpt ?? message.anchor?.label ?? "",
                        userQuestion: previous?.text ?? "",
                        source: "companion",
                      });
                      if (window.innerWidth < 1280) shell?.closeRight();
                    }}
                  >
                    给作者留言
                  </button>
                )}
              </div>
            </article>
          );
        })}
      </div>
      {hasNew && (
        <button
          type="button"
          className="new-reply"
          onClick={() => {
            const node = listRef.current?.closest(".agent-panel");
            if (node instanceof HTMLElement) node.scrollTop = node.scrollHeight;
            pinned.current = true;
            setHasNew(false);
          }}
        >
          有新回复
        </button>
      )}
    </div>
  );
}
