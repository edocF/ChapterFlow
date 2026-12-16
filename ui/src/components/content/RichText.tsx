import { SafeMarkdown } from "../reading/SafeMarkdown";

export function RichText({ content }: { content: string }) {
  return <SafeMarkdown content={content} className="rich-text" />;
}
