export function UnsupportedBlock({ type }: { type?: string }) {
  return <div className="unsupported-block" role="note">暂不支持的内容块{type ? `：${type}` : ""}</div>;
}
