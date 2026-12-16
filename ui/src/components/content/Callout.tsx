import { AlertTriangle, CircleHelp, Info, Lightbulb } from "lucide-react";
import { RichText } from "./RichText";

const icons = {
  note: Info,
  tip: Lightbulb,
  warning: AlertTriangle,
  misconception: CircleHelp,
};

const fallbackTitles = {
  note: "补充说明",
  tip: "学习提示",
  warning: "注意",
  misconception: "常见误区",
};

type CalloutTone = keyof typeof icons;

export function Callout({ tone, title, body }: { tone: CalloutTone; title?: string; body: string }) {
  const Icon = icons[tone];
  return (
    <aside className={`callout callout--${tone}`}>
      <Icon size={17} aria-hidden="true" />
      <div>
        <h3>{title ?? fallbackTitles[tone]}</h3>
        <RichText content={body} />
      </div>
    </aside>
  );
}
