import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

export function SafeMarkdown({ content }: { content: string }) {
  return (
    <div className="safe-markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        allowedElements={["p", "ul", "ol", "li", "strong", "em", "a", "code", "pre", "blockquote"]}
        unwrapDisallowed
        components={{
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
