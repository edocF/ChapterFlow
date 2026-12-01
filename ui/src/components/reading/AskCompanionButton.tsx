import { useShellControls } from "../../app/AppShell";
import { useOptionalReadingSession } from "../../reading/ReadingSession";
import type { PassageKind } from "../../reading/types";

export function AskCompanionButton({
  kind,
  elementId,
  label,
  excerpt,
}: {
  kind: PassageKind;
  elementId: string;
  label: string;
  excerpt: string;
}) {
  const session = useOptionalReadingSession();
  const shell = useShellControls();
  if (!session) return null;

  return (
    <button
      type="button"
      className="text-button ask-companion"
      onClick={() => {
        session.ask({ kind, elementId, label, excerpt });
        shell?.openRight();
      }}
    >
      问陪读
    </button>
  );
}
