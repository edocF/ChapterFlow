import { BookmarkCheck, X } from "lucide-react";

export function ResumeBanner({
  onDismiss,
  place = "判断曲线为什么移动",
  pending = 0,
}: {
  onDismiss: () => void;
  place?: string;
  pending?: number;
}) {
  return (
    <div className="resume-banner" role="status">
      <BookmarkCheck size={18} aria-hidden="true" />
      <div>
        <strong>进度已保存</strong>
        <span>下次将从“{place}”继续</span>
        {pending > 0 && <span>还有 {pending} 道练习未提交</span>}
      </div>
      <button type="button" aria-label="关闭进度提示" onClick={onDismiss}><X size={16} /></button>
    </div>
  );
}
