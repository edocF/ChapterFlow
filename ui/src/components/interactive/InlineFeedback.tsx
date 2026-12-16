import { AlertCircle, CheckCircle2, Clock3, Info } from "lucide-react";
import { RichText } from "../content/RichText";

const icons = {
  correct: CheckCircle2,
  incorrect: AlertCircle,
  pending: Clock3,
  neutral: Info,
};

export function InlineFeedback({
  tone,
  title,
  body,
}: {
  tone: keyof typeof icons;
  title: string;
  body: string;
}) {
  const Icon = icons[tone];
  return (
    <div className={`inline-feedback inline-feedback--${tone}`} role="status" aria-live="polite">
      <Icon size={18} aria-hidden="true" />
      <div><strong>{title}</strong><RichText content={body} /></div>
    </div>
  );
}
