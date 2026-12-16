import { ChevronLeft, ChevronRight } from "lucide-react";
import { createContext, useContext, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { ThemeToggle } from "../components/system/ThemeToggle";

type AppShellProps = {
  title: string;
  left: ReactNode;
  main: ReactNode;
  right: ReactNode;
  composer?: ReactNode;
  actions?: ReactNode;
  onHome?: () => void;
  rightLabel?: string;
  demo?: boolean;
};

type ShellControls = {
  openLeft: () => void;
  closeLeft: () => void;
  openRight: () => void;
  closeRight: () => void;
};

const WIDTH_KEY = "chapterflow.rail-widths";

function clampWidth(value: number, min: number, max: number, fallback: number) {
  if (!Number.isFinite(value)) return fallback;
  return Math.min(max, Math.max(min, value));
}

function loadRailWidths() {
  try {
    const raw = JSON.parse(localStorage.getItem(WIDTH_KEY) ?? "") as { left?: unknown; right?: unknown };
    return {
      left: clampWidth(Number(raw.left), 220, 560, 300),
      right: clampWidth(Number(raw.right), 240, 520, 340),
    };
  } catch {
    return { left: 300, right: 340 };
  }
}

const ShellContext = createContext<ShellControls | null>(null);

export function useShellControls() {
  return useContext(ShellContext);
}

export function AppShell({ title, left, main, right, composer, actions, onHome, rightLabel = "陪读", demo = true }: AppShellProps) {
  const startsWide = () => typeof window === "undefined" || window.innerWidth >= 1280;
  const [leftOpen, setLeftOpen] = useState(startsWide);
  const [rightOpen, setRightOpen] = useState(startsWide);
  const [compact, setCompact] = useState(() => typeof window !== "undefined" && window.innerWidth < 768);
  const [leftWidth, setLeftWidth] = useState(() => loadRailWidths().left);
  const [rightWidth, setRightWidth] = useState(() => loadRailWidths().right);
  const widths = useRef({ left: leftWidth, right: rightWidth });
  widths.current = { left: leftWidth, right: rightWidth };
  useEffect(() => {
    let wasWide = startsWide();
    let wasCompact = window.innerWidth < 768;
    const onResize = () => {
      const isWide = startsWide();
      const isCompact = window.innerWidth < 768;
      if (isCompact !== wasCompact) {
        wasCompact = isCompact;
        setCompact(isCompact);
      }
      if (isWide === wasWide) return;
      wasWide = isWide;
      setLeftOpen(isWide);
      setRightOpen(isWide);
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || window.innerWidth >= 1280) return;
      if (document.querySelector(".handoff-preview")) return;
      if (rightOpen) {
        setRightOpen(false);
        document.getElementById("companion-edge")?.focus();
        return;
      }
      if (leftOpen) {
        setLeftOpen(false);
        document.getElementById("route-edge")?.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [leftOpen, rightOpen]);

  const shell = useMemo<ShellControls>(() => ({
    closeLeft: () => setLeftOpen(false),
    openLeft: () => {
      setLeftOpen(true);
      if (window.innerWidth < 1280) setRightOpen(false);
    },
    openRight: () => {
      setRightOpen(true);
      if (window.innerWidth < 1280) setLeftOpen(false);
    },
    closeRight: () => {
      setRightOpen(false);
      document.getElementById("companion-edge")?.focus();
    },
  }), []);

  const startResize = (side: "left" | "right") => (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const startWidth = side === "left" ? widths.current.left : widths.current.right;
    const previousCursor = document.body.style.cursor;
    const previousUserSelect = document.body.style.userSelect;
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";

    const move = (moveEvent: PointerEvent) => {
      const delta = moveEvent.clientX - startX;
      const next = side === "left" ? startWidth + delta : startWidth - delta;
      const width = clampWidth(next, 220, 560, startWidth);
      if (side === "left") {
        widths.current.left = width;
        setLeftWidth(width);
      } else {
        widths.current.right = width;
        setRightWidth(width);
      }
    };
    const stop = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
      document.body.style.cursor = previousCursor;
      document.body.style.userSelect = previousUserSelect;
      localStorage.setItem(WIDTH_KEY, JSON.stringify(widths.current));
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
  };

  const toggleLeft = () => {
    setLeftOpen((open) => {
      const next = !open;
      if (next && window.innerWidth < 1280) setRightOpen(false);
      return next;
    });
  };

  const toggleRight = () => {
    setRightOpen((open) => {
      const next = !open;
      if (next && window.innerWidth < 1280) setLeftOpen(false);
      return next;
    });
  };

  return (
    <ShellContext.Provider value={shell}>
      <div
        className="app-shell"
        data-left-open={leftOpen}
        data-right-open={rightOpen}
        style={{
          ["--rail-left" as string]: `${leftOpen ? leftWidth : 28}px`,
          ["--rail-right" as string]: `${rightOpen ? rightWidth : 28}px`,
        }}
      >
        <header className="app-header">
          <div className="header-leading">
            <div className="brand" aria-label="ChapterFlow">
              <span className="brand-mark" aria-hidden="true">
                <span />
                <span />
                <span />
              </span>
              <span>ChapterFlow</span>
            </div>
            {onHome && (
              <button type="button" className="text-button header-tool" onClick={onHome}>书架</button>
            )}
            {demo && <span className="demo-badge">演示模式</span>}
            <span className="header-separator" aria-hidden="true" />
            <span className="task-title" title={title}>{title}</span>
          </div>
          <div className="header-actions">
            {actions}
            <ThemeToggle />
            <button type="button" className="avatar-button" aria-label="用户菜单">F</button>
          </div>
        </header>

        <div className="workspace">
          <div className="rail-slot rail-slot-left" data-open={leftOpen}>
            {leftOpen && (
              <aside id="route-rail" className="left-rail" aria-label="目录">
                {compact && (
                  <button type="button" className="rail-back" onClick={() => { setLeftOpen(false); document.getElementById("route-edge")?.focus(); }}>
                    返回
                  </button>
                )}
                {left}
              </aside>
            )}
            <button
              id="route-edge"
              type="button"
              className="rail-edge"
              aria-label={leftOpen ? "收起目录" : "展开目录"}
              aria-expanded={leftOpen}
              aria-controls="route-rail"
              onClick={toggleLeft}
              onPointerDown={(event) => event.stopPropagation()}
            >
              {leftOpen ? <ChevronLeft size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}
            </button>
            {leftOpen && (
              <div
                className="rail-resize rail-resize-left"
                role="separator"
                aria-orientation="vertical"
                aria-label="拖动调整目录栏宽度"
                aria-valuenow={leftWidth}
                onPointerDown={startResize("left")}
              />
            )}
          </div>

          <main className="reading-canvas">{main}</main>

          <div className="rail-slot rail-slot-right" data-open={rightOpen}>
            <button
              id="companion-edge"
              type="button"
              className="rail-edge"
              aria-label={rightOpen ? `收起${rightLabel}` : `展开${rightLabel}`}
              aria-expanded={rightOpen}
              aria-controls="companion-rail"
              onClick={toggleRight}
              onPointerDown={(event) => event.stopPropagation()}
            >
              {rightOpen ? <ChevronRight size={16} aria-hidden="true" /> : <ChevronLeft size={16} aria-hidden="true" />}
            </button>
            {rightOpen && (
              <div
                className="rail-resize rail-resize-right"
                role="separator"
                aria-orientation="vertical"
                aria-label="拖动调整陪读栏宽度"
                aria-valuenow={rightWidth}
                onPointerDown={startResize("right")}
              />
            )}
            {rightOpen && (
              <aside id="companion-rail" className="right-rail" aria-label={rightLabel}>
                {compact && (
                  <button type="button" className="rail-back" onClick={() => { setRightOpen(false); document.getElementById("companion-edge")?.focus(); }}>
                    返回
                  </button>
                )}
                <div className="right-rail-body">{right}</div>
                {composer && <section className="composer-dock" aria-label="章节交流">{composer}</section>}
              </aside>
            )}
          </div>
        </div>
      </div>
    </ShellContext.Provider>
  );
}
