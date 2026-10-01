import { Copy } from "lucide-react";
import { useState } from "react";

export function CodeBlock({ code, language, title }: { code: string; language?: string; title?: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    await navigator.clipboard?.writeText(code);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1200);
  };

  return (
    <div className="code-block">
      <div className="code-header">
        <span>{title ?? language ?? "代码"}</span>
        <button type="button" onClick={copy} aria-label="复制代码">
          <Copy size={14} aria-hidden="true" />
          {copied ? "已复制" : "复制"}
        </button>
      </div>
      <pre><code data-language={language}>{code}</code></pre>
    </div>
  );
}
