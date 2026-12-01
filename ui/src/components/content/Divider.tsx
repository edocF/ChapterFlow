export function Divider({ label }: { label?: string }) {
  return (
    <div className="chapter-divider" role="separator" aria-label={label}>
      {label && <span>{label}</span>}
    </div>
  );
}
