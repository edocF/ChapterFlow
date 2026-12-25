import { useEffect, useMemo, useRef, useState } from "react";
import { useOptionalLearningRuntime } from "../../chapter/LearningRuntime";

type Props = {
  title: string;
  html: string;
  css?: string;
  javascript?: string;
  height?: number;
  description?: string;
  interaction_id?: string;
  telemetry_fields?: string[];
};

const MAX_TELEMETRY_BYTES = 8192;
const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);

function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const tag = Object.prototype.toString.call(value);
  if (tag !== "[object Object]") return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function hasInvalidTelemetryValue(value: unknown, seen: WeakSet<object>): boolean {
  if (value === null) return false;
  const kind = typeof value;
  if (kind === "string" || kind === "boolean") return false;
  if (kind === "number") return !Number.isFinite(value);
  if (kind === "object") {
    const obj = value as object;
    if (seen.has(obj)) return true;
    seen.add(obj);
    if (Array.isArray(obj)) {
      return obj.some((item) => hasInvalidTelemetryValue(item, seen));
    }
    if (!isPlainObject(obj)) return true;
    return Object.values(obj).some((item) => hasInvalidTelemetryValue(item, seen));
  }
  return true;
}

export function parseSimulatorBridgeMessage(
  event: MessageEvent,
  expectedId: string,
  allowedFields?: ReadonlySet<string>,
): Record<string, unknown> | null {
  try {
    if (!expectedId) return null;
    if (typeof event.origin === "string" && event.origin !== "" && event.origin !== "null") {
      return null;
    }
    const data = event.data;
    if (!isPlainObject(data)) return null;
    if (data.type !== "chapterflow:telemetry") return null;
    if (data.interaction_id !== expectedId) return null;

    const rawPayload = data.payload;
    if (!isPlainObject(rawPayload)) return null;
    if (hasInvalidTelemetryValue(rawPayload, new WeakSet())) return null;

    const serialized = JSON.stringify(rawPayload);
    if (typeof serialized !== "string") return null;
    if (new TextEncoder().encode(serialized).length > MAX_TELEMETRY_BYTES) return null;

    const result: Record<string, unknown> = {};
    const filterByAllowlist = Boolean(allowedFields && allowedFields.size > 0);
    for (const [key, value] of Object.entries(rawPayload)) {
      if (FORBIDDEN_KEYS.has(key)) continue;
      if (filterByAllowlist && !allowedFields!.has(key)) continue;
      result[key] = value;
    }
    if (Object.keys(result).length === 0) {
      return null;
    }
    return result;
  } catch {
    return null;
  }
}
const policy = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; frame-src 'none'; worker-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'";
const escape = (value: string) => value.replaceAll("&", "&amp;").replaceAll('"', "&quot;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");

const LIGHT_FALLBACK: Record<string, string> = {
  "--bg-app": "#f6f7f5",
  "--bg-canvas": "#ffffff",
  "--bg-elevated": "#f9faf8",
  "--bg-inset": "#f2f4f1",
  "--bg-hover": "#e5e8e3",
  "--border-subtle": "#e2e5e0",
  "--border-strong": "#cdd2ca",
  "--text-primary": "#161b22",
  "--text-secondary": "#4b5563",
  "--text-tertiary": "#717b86",
  "--accent": "#1e4d6b",
  "--accent-hover": "#163b53",
  "--on-accent": "#ffffff",
  "--accent-soft": "#ebf2f7",
  "--accent-border": "#bfd4e3",
  "--success": "#236b52",
  "--success-soft": "#eaf5f0",
  "--warning": "#9a6118",
  "--warning-soft": "#fdf5e7",
  "--danger": "#a63a3a",
  "--danger-soft": "#fceeee",
  "--code-bg": "#141920",
  "--code-text": "#e6edf3",
  "--font-ui": '"Plus Jakarta Sans", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", system-ui, -apple-system, sans-serif',
  "--font-mono": '"JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", monospace',
};

const DARK_FALLBACK: Record<string, string> = {
  "--bg-app": "#101317",
  "--bg-canvas": "#181d24",
  "--bg-elevated": "#1e242d",
  "--bg-inset": "#13171d",
  "--bg-hover": "#262e39",
  "--border-subtle": "#262e38",
  "--border-strong": "#37414f",
  "--text-primary": "#edf1f5",
  "--text-secondary": "#9ca7b5",
  "--text-tertiary": "#6e7b8b",
  "--accent": "#6bb0d6",
  "--accent-hover": "#85c1e2",
  "--on-accent": "#0c141b",
  "--accent-soft": "#1a2b37",
  "--accent-border": "#2c4a5e",
  "--success": "#58b891",
  "--success-soft": "#172b24",
  "--warning": "#dba554",
  "--warning-soft": "#2c2416",
  "--danger": "#df7474",
  "--danger-soft": "#2e1c1e",
  "--code-bg": "#0d1015",
  "--code-text": "#e6edf3",
  "--font-ui": LIGHT_FALLBACK["--font-ui"],
  "--font-mono": LIGHT_FALLBACK["--font-mono"],
};

function resolveThemeMode(): "light" | "dark" {
  if (typeof document === "undefined") return "light";
  const attr = document.documentElement.dataset.theme;
  if (attr === "dark") return "dark";
  if (attr === "light") return "light";
  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  return "light";
}

function readThemeVars(mode: "light" | "dark"): string {
  const fallback = mode === "dark" ? DARK_FALLBACK : LIGHT_FALLBACK;
  const computed = typeof document !== "undefined" && typeof getComputedStyle === "function"
    ? getComputedStyle(document.documentElement)
    : null;
  const resolved: Record<string, string> = {};
  const pairs = Object.entries(fallback).map(([name, defaultValue]) => {
    const value = computed?.getPropertyValue(name).trim() || defaultValue;
    resolved[name] = value;
    return `${name}:${value}`;
  });
  pairs.push(
    `--cf-bg:${resolved["--bg-canvas"]}`,
    `--cf-fg:${resolved["--text-primary"]}`,
    `--cf-accent:${resolved["--accent"]}`,
    `--cf-border:${resolved["--border-subtle"]}`,
    `color-scheme:${mode}`,
    "--radius-control:8px",
    "--radius-container:12px",
  );
  return pairs.join(";");
}

function unwrapHtmlDocument(rawHtml: string): { styles: string; body: string } {
  if (!/^\s*(?:<!--[\s\S]*?-->\s*)*(?:<!doctype\b|<html\b)/i.test(rawHtml)) {
    return { styles: "", body: rawHtml };
  }
  const styleMatches: string[] = [];
  const headMatch = rawHtml.match(/<head\b[^>]*>([\s\S]*?)<\/head>/i);
  if (headMatch) {
    for (const match of headMatch[1].matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)) {
      if (match[1]) styleMatches.push(match[1]);
    }
  }
  const bodyMatch = rawHtml.match(/<body\b[^>]*>([\s\S]*?)<\/body>/i);
  if (bodyMatch) {
    return { styles: styleMatches.join("\n"), body: bodyMatch[1].trim() };
  }
  let stripped = rawHtml
    .replace(/<!doctype[^>]*>/gi, "")
    .replace(/<head\b[^>]*>[\s\S]*?<\/head>/gi, "")
    .replace(/<\/?html\b[^>]*>/gi, "")
    .replace(/<\/?body\b[^>]*>/gi, "");
  if (!headMatch) {
    stripped = stripped.replace(/<style\b[^>]*>([\s\S]*?)<\/style>/gi, (_full, cssText: string) => {
      if (cssText) styleMatches.push(cssText);
      return "";
    });
  }
  return { styles: styleMatches.join("\n"), body: stripped.trim() };
}

function useDocumentThemeMode(): "light" | "dark" {
  const [mode, setMode] = useState<"light" | "dark">(resolveThemeMode);
  useEffect(() => {
    const sync = () => setMode(resolveThemeMode());
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    const media = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    media?.addEventListener("change", sync);
    return () => {
      observer.disconnect();
      media?.removeEventListener("change", sync);
    };
  }, []);
  return mode;
}

const DEMO_BASE_CSS = `
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:var(--bg-canvas);color:var(--text-primary);font:14.5px/1.65 var(--font-ui)}
body{padding:18px 20px}
h1,h2,h3,h4{margin:0 0 10px;color:var(--text-primary);line-height:1.35}
p{margin:0 0 10px;color:var(--text-secondary)}
label{color:var(--text-primary);font-size:13.5px}
input,button,select,textarea{font:inherit;color:var(--text-primary)}
input:not([type="range"]):not([type="checkbox"]):not([type="radio"]),select,textarea{
  background:var(--bg-elevated);border:1px solid var(--border-strong);border-radius:var(--radius-control);padding:6px 10px;
}
input[type="range"],input[type="checkbox"],input[type="radio"]{accent-color:var(--accent)}
button{
  cursor:pointer;padding:6px 12px;border-radius:var(--radius-control);
  border:1px solid var(--border-strong);background:var(--bg-elevated);color:var(--text-primary);
}
button:hover{background:var(--bg-hover);border-color:var(--accent)}
button.primary{background:var(--accent);border-color:var(--accent);color:var(--on-accent)}
button.primary:hover{background:var(--accent-hover)}
pre,code{font-family:var(--font-mono)}
pre{white-space:pre-wrap;padding:10px 12px;border-radius:var(--radius-control);background:var(--code-bg);color:var(--code-text)}
code{padding:1px 5px;border-radius:4px;background:var(--bg-inset);color:var(--text-primary)}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:6px 10px;border:1px solid var(--border-subtle);text-align:left}
th{background:var(--bg-elevated);color:var(--text-primary)}
`;

/** Authored browser code runs only after a click, in an opaque-origin frame with optional validated telemetry bridge. */
export function InteractiveDemo({
  title,
  html,
  css = "",
  javascript = "",
  height = 360,
  description,
  interaction_id,
  telemetry_fields,
}: Props) {
  const mode = useDocumentThemeMode();
  const runtime = useOptionalLearningRuntime();
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const attemptRef = useRef(1);
  const contentKey = useMemo(() => JSON.stringify([title, html, css, javascript]), [title, html, css, javascript]);
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [generation, setGeneration] = useState(0);
  const running = activeKey === contentKey;
  const allowedFields = useMemo(
    () => (telemetry_fields && telemetry_fields.length > 0 ? new Set(telemetry_fields) : undefined),
    [telemetry_fields],
  );

  useEffect(() => {
    if (!running || !interaction_id || !runtime) return;
    const handleMessage = (event: MessageEvent) => {
      const frameWindow = iframeRef.current?.contentWindow;
      if (event.source != null && frameWindow != null && event.source !== frameWindow) {
        return;
      }
      const payload = parseSimulatorBridgeMessage(event, interaction_id, allowedFields);
      if (!payload) return;
      if (runtime.emit("answer_submitted", interaction_id, attemptRef.current, payload)) {
        attemptRef.current += 1;
      }
    };
    window.addEventListener("message", handleMessage);
    return () => {
      window.removeEventListener("message", handleMessage);
    };
  }, [running, interaction_id, allowedFields, runtime]);

  const source = useMemo(() => {
    const themeVars = readThemeVars(mode);
    const { styles: docStyles, body } = unwrapHtmlDocument(html);
    const combinedCss = [docStyles, css].filter(Boolean).join("\n").replace(/<\/style/gi, "<\\/style");
    return `<!doctype html><html lang="zh-CN" data-theme="${mode}"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${escape(policy)}"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${escape(title)}</title><style>:root{${themeVars}}${DEMO_BASE_CSS}${combinedCss}</style></head><body>${body}<script>${javascript.replace(/<\/script/gi, "<\\/script")}</script></body></html>`;
  }, [title, html, css, javascript, mode]);
  return <section className="interactive-demo" aria-label={title}>
    <header><div><span className="eyebrow">交互实验</span><h3>{title}</h3></div><div className="interactive-demo-actions">
      {running ? <><button className="text-button" onClick={() => setGeneration((value) => value + 1)}>重置实验</button><button className="text-button" onClick={() => setActiveKey(null)}>停止交互</button></>
        : <button className="primary-button" onClick={() => setActiveKey(contentKey)}>启动交互</button>}
    </div></header>
    {description && <p className="interactive-demo-description">{description}</p>}
    {running ? <iframe ref={iframeRef} key={`${generation}:${mode}`} title={title} sandbox="allow-scripts" referrerPolicy="no-referrer" srcDoc={source} style={{ height }} />
      : <p className="interactive-demo-placeholder">启动后可以操作本章实验，观察参数变化带来的结果。</p>}
  </section>;
}
