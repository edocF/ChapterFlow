import katex from "katex";

export function Formula({ latex, label }: { latex: string; label?: string }) {
  const html = katex.renderToString(latex, {
    displayMode: true,
    throwOnError: false,
    strict: "ignore",
  });
  return (
    <figure className="formula-block">
      <div
        className="formula-katex"
        role="math"
        aria-label={label ?? `公式：${latex}`}
        dangerouslySetInnerHTML={{ __html: html }}
      />
      {label && <figcaption>{label}</figcaption>}
    </figure>
  );
}
