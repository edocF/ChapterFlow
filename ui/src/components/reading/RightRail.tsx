import { useEffect } from "react";
import { useReadingSession } from "../../reading/ReadingSession";
import { CompanionPanel } from "./CompanionPanel";
import { PassageReference } from "./PassageReference";
import { RoleComposer } from "./RoleComposer";

export function RightRail() {
  const session = useReadingSession();

  useEffect(() => {
    if (!session.focusComposer) return;
    document.getElementById("companion-input")?.focus();
    session.consumeFocus();
  }, [session]);

  return (
    <div className="agent-rail">
      <label className="demo-fault">
        演示模式
        <select aria-label="演示故障" value={session.demoFault} onChange={(event) => session.setDemoFault(event.target.value as typeof session.demoFault)}>
          <option value="none">正常回复</option>
          <option value="reply_fail">下次回复失败</option>
          <option value="reply_interrupt">下次回复中断</option>
          <option value="feedback_fail">下次反馈失败</option>
        </select>
      </label>
      <div className="agent-panel" id="panel-companion">
        <CompanionPanel />
      </div>
      <RoleComposer
        id="companion-input"
        label="向陪读提问"
        placeholder="问问这一章哪里没看懂"
        value={session.draft}
        receiver="陪读"
        actionLabel={session.sending ? "发送中" : "发送给陪读"}
        disabled={session.sending}
        onChange={session.setDraft}
        onSubmit={() => session.sendCompanion()}
        extra={session.reference ? <PassageReference compact reference={session.reference} onRemove={session.clearReference} /> : undefined}
      />
    </div>
  );
}
