import { RichText } from "./RichText";

const labels = {
  example: "例子",
  counterexample: "反例",
  application: "应用",
};

export function Example({
  title,
  body,
  kind = "example",
}: {
  title: string;
  body: string;
  kind?: keyof typeof labels;
}) {
  return (
    <article className={`example-block example-block--${kind}`}>
      <span className="block-kicker">{labels[kind]}</span>
      <h3>{title}</h3>
      <RichText content={body} />
    </article>
  );
}
