import { Check, CloudOff, LoaderCircle } from "lucide-react";

export type SaveStatus = "saving" | "saved" | "offline";

export function SaveState({ status }: { status: SaveStatus }) {
  const content = {
    saving: { icon: LoaderCircle, label: "正在保存" },
    saved: { icon: Check, label: "已保存" },
    offline: { icon: CloudOff, label: "离线，稍后同步" },
  }[status];
  const Icon = content.icon;
  return <span className={`save-state save-state--${status}`}><Icon size={13} aria-hidden="true" />{content.label}</span>;
}
