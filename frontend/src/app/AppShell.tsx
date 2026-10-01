import { PanelLeftClose, PanelRightClose } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { DrawerToggle } from "../components/system/DrawerToggle";
import { ThemeToggle } from "../components/system/ThemeToggle";

type AppShellProps = {
  title: string;
  left: ReactNode;
  main: ReactNode;
  right: ReactNode;
  composer: ReactNode;
};

export function AppShell({ title, left, main, right, composer }: AppShellProps) {
  const startsWide = () => typeof window === "undefined" || window.innerWidth >= 1280;
  const [leftOpen, setLeftOpen] = useState(startsWide);
  const [rightOpen, setRightOpen] = useState(startsWide);

  useEffect(() => {
    let wasWide = startsWide();
    const onResize = () => {
      const isWide = startsWide();
      if (isWide === wasWide) return;
      wasWide = isWide;
      setLeftOpen(isWide);
      setRightOpen(isWide);
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  return (
    <div
      className="app-shell"
      data-left-open={leftOpen}
      data-right-open={rightOpen}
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
          <span className="header-separator" aria-hidden="true" />
          <span className="task-title" title={title}>{title}</span>
        </div>

        <div className="header-actions">
          <DrawerToggle
            expanded={leftOpen}
            expandedLabel="收起学习路线"
            collapsedLabel="展开学习路线"
            controls="learning-roadmap"
            icon={<PanelLeftClose size={17} strokeWidth={1.8} aria-hidden="true" />}
            onToggle={() => setLeftOpen((value) => !value)}
          />
          <DrawerToggle
            expanded={rightOpen}
            expandedLabel="收起学习上下文"
            collapsedLabel="展开学习上下文"
            controls="learning-context"
            icon={<PanelRightClose size={17} strokeWidth={1.8} aria-hidden="true" />}
            onToggle={() => setRightOpen((value) => !value)}
          />
          <ThemeToggle />
          <button type="button" className="avatar-button" aria-label="用户菜单">
            F
          </button>
        </div>
      </header>

      <div className="workspace">
        {leftOpen && (
          <aside id="learning-roadmap" className="left-rail" aria-label="学习路线">
            {left}
          </aside>
        )}

        <main className="reading-canvas">{main}</main>

        {rightOpen && (
          <aside id="learning-context" className="right-rail" aria-label="学习上下文">
            {right}
          </aside>
        )}
      </div>

      <section className="composer-dock" aria-label="章节交流">
        {composer}
      </section>
    </div>
  );
}
