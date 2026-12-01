import type { ReactNode } from "react";

type DrawerToggleProps = {
  id?: string;
  expanded: boolean;
  expandedLabel: string;
  collapsedLabel: string;
  controls: string;
  icon: ReactNode;
  onToggle: () => void;
};

export function DrawerToggle({
  id,
  expanded,
  expandedLabel,
  collapsedLabel,
  controls,
  icon,
  onToggle,
}: DrawerToggleProps) {
  return (
    <button
      id={id}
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
