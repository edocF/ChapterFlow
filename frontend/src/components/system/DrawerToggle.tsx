import type { ReactNode } from "react";

type DrawerToggleProps = {
  expanded: boolean;
  expandedLabel: string;
  collapsedLabel: string;
  controls: string;
  icon: ReactNode;
  onToggle: () => void;
};

export function DrawerToggle({
  expanded,
  expandedLabel,
  collapsedLabel,
  controls,
  icon,
  onToggle,
}: DrawerToggleProps) {
  return (
    <button
      type="button"
      className="icon-button"
      aria-label={expanded ? expandedLabel : collapsedLabel}
      aria-controls={controls}
      aria-expanded={expanded}
      onClick={onToggle}
    >
      {icon}
    </button>
  );
}
