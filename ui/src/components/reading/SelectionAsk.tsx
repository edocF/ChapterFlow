import { useEffect, useState } from "react";
import { useShellControls } from "../../app/AppShell";
import { useOptionalReadingSession } from "../../reading/ReadingSession";

type SelectionBox = {
  x: number;
  y: number;
  text: string;
  elementId: string;
  label: string;
};

export function SelectionAsk() {
  const session = useOptionalReadingSession();
  const shell = useShellControls();
  const [box, setBox] = useState<SelectionBox | null>(null);

  useEffect(() => {
    if (!session) return undefined;
    const onMouseUp = (event: MouseEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest(".selection-menu, .author-note, textarea, input")) return;
      const selection = window.getSelection();
      if (!selection || selection.isCollapsed || !selection.rangeCount) {
        setBox(null);
        return;
      }
      const text = selection.toString().replace(/\s+/g, " ").trim();
      const anchor = selection.anchorNode;
      const chapter = document.querySelector(".chapter-document");
      if (text.length < 2 || !chapter || !anchor || !chapter.contains(anchor)) {
        setBox(null);
        return;
      }
      const element = anchor instanceof Element ? anchor : anchor.parentElement;
      const block = element?.closest("[data-block-id]");
      const rect = selection.getRangeAt(0).getBoundingClientRect();
      setBox({
        x: rect.left + rect.width / 2,
        y: rect.top,
        text: text.slice(0, 280),
        elementId: block?.getAttribute("data-block-id") ?? "block-selection",
        label: block?.getAttribute("data-block-label") ?? "选中的原文",
      });
    };
    document.addEventListener("mouseup", onMouseUp);
    return () => document.removeEventListener("mouseup", onMouseUp);
  }, [session]);

  if (!session || !box) return null;

  const clear = () => {
    setBox(null);
    window.getSelection()?.removeAllRanges();
  };

  return (
    <div className="selection-menu" role="group" aria-label="对选中文字" style={{ left: box.x, top: box.y }}>
      <button
        type="button"
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => {
          session.ask({
            kind: "passage",
            elementId: box.elementId,
            label: box.label,
            excerpt: box.text,
          });
          shell?.openRight();
          clear();
        }}
      >
        问陪读
      </button>
      <button
        type="button"
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => {
          session.openNote({
            elementId: box.elementId,
            label: box.label,
            excerpt: box.text,
            source: "annotation",
          });
          clear();
        }}
      >
        给作者留言
      </button>
    </div>
  );
}
