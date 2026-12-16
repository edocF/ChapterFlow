import { Lightbulb } from "lucide-react";
import { useState } from "react";
import { useLearningRuntime } from "../../chapter/LearningRuntime";
import { RichText } from "../content/RichText";

export function Hint({ interaction_id, label = "查看提示", content }: { interaction_id: string; label?: string; content: string }) {
  const runtime = useLearningRuntime();
  const [open, setOpen] = useState(false);

  const reveal = () => {
    if (!open) {
      runtime.markHintUsed(interaction_id);
      runtime.emit("hint_opened", interaction_id, 1);
    }
    setOpen((value) => !value);
  };

  return (
    <div className={open ? "hint is-open" : "hint"}>
      <button type="button" onClick={reveal} aria-expanded={open}>
        <Lightbulb size={16} aria-hidden="true" />{label}
      </button>
      {open && <div className="hint-body"><RichText content={content} /></div>}
    </div>
  );
}
