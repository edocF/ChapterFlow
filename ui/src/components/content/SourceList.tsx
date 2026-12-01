type Source = { title: string; url: string; publisher?: string; note?: string };

export function SourceList({ title = "资料来源", sources }: { title?: string; sources: Source[] }) {
  return (
    <section className="source-list" aria-labelledby="source-list-title">
      <h2 id="source-list-title">{title}</h2>
      <ol>
        {sources.map((source) => (
          <li key={source.url}>
            <a href={source.url} target="_blank" rel="noreferrer noopener">{source.title}</a>
            {source.publisher && <span>{source.publisher}</span>}
            {source.note && <p>{source.note}</p>}
          </li>
        ))}
      </ol>
    </section>
  );
}
