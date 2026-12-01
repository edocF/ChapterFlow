export function Quote({ text, cite }: { text: string; cite?: string }) {
  return (
    <figure className="chapter-quote">
      <blockquote>{text}</blockquote>
      {cite && <figcaption>— {cite}</figcaption>}
    </figure>
  );
}
