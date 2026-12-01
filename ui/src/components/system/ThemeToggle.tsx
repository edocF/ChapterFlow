import { Monitor, Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";

export type Theme = "system" | "light" | "dark";

const STORAGE_KEY = "chapterflow-theme";
const themes: Theme[] = ["system", "light", "dark"];
const labels: Record<Theme, string> = {
  system: "跟随系统",
  light: "浅色",
  dark: "深色",
};

function readTheme(): Theme {
  const stored = localStorage.getItem(STORAGE_KEY);
  return themes.includes(stored as Theme) ? (stored as Theme) : "system";
}

const icons = {
  system: Monitor,
  light: Sun,
  dark: Moon,
};

export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(readTheme);
  const Icon = icons[theme];

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  const cycleTheme = () => {
    const nextTheme = themes[(themes.indexOf(theme) + 1) % themes.length];
    localStorage.setItem(STORAGE_KEY, nextTheme);
    setTheme(nextTheme);
  };

  return (
    <button
      type="button"
      className="icon-button"
      aria-label={`主题：${labels[theme]}`}
      title={`主题：${labels[theme]}`}
      onClick={cycleTheme}
    >
      <Icon size={17} strokeWidth={1.8} aria-hidden="true" />
    </button>
  );
}
