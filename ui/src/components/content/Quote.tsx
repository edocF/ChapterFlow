import { RichText } from "./RichText";

export function Quote({ text, cite }: { text: string; cite?: string }) {
  return (
    <figure className="chapter-quote">
      <blockquote><RichText content={text} /></blockquote>
      {cite && <figcaption>— {cite}</figcaption>}
    </figure>
  );
}
