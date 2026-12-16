import { Copy } from "lucide-react";
import { Children, isValidElement, useState, type ReactNode } from "react";
import { AskCompanionButton } from "../reading/AskCompanionButton";
import { anchorId } from "../../reading/anchors";

export function MarkdownCodeBlock({ children }: { children?: ReactNode }) {
  const child = Children.toArray(children)[0];
  if (!isValidElement<{ className?: string; children?: string }>(child)) return <pre>{children}</pre>;
  const language = /(?:^|\s)language-([^\s]+)/.exec(child.props.className ?? "")?.[1];
  return <CodeBlock code={String(child.props.children ?? "").replace(/\n$/, "")} language={language} />;
}

export function CodeBlock({ code, language, title }: { code: string; language?: string; title?: string }) {
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState(false);
  const id = anchorId("code", title ?? language ?? "snippet");
  const copy = async () => {
    try {
      if (!navigator.clipboard) throw new Error("Clipboard unavailable");
      await navigator.clipboard.writeText(code);
      setCopied(true); setCopyError(false);
      window.setTimeout(() => setCopied(false), 1200);
    } catch { setCopyError(true); }
  };

  return (
    <div className="code-block" id={id} data-block-id={id} data-block-label={title ?? "代码"}>
      <div className="code-header">
        <span>{title ?? language ?? "代码"}</span>
        {title && language && <small className="code-language">{language}</small>}
        <AskCompanionButton kind="code" elementId={id} label={title ?? "代码"} excerpt={code.slice(0, 180)} />
        <button type="button" onClick={copy} aria-label="复制代码">
          <Copy size={14} aria-hidden="true" />
          {copyError ? "复制失败" : copied ? "已复制" : "复制"}
        </button>
      </div>
      <pre><code data-language={language}>{code}</code></pre>
    </div>
  );
}
