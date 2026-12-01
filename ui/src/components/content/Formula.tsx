export function Formula({ latex, label }: { latex: string; label?: string }) {
  return (
    <figure className="formula-block">
      <div role="math" aria-label={label ?? `公式：${latex}`}><code>{latex}</code></div>
      {label && <figcaption>{label}</figcaption>}
    </figure>
  );
}
