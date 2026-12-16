export class HttpError extends Error {
  constructor(public status: number, public code = "http_error") { super(`ChapterFlow ${code} (${status})`); }
}

export class ProtocolError extends Error {
  constructor(public code = "invalid_response") { super(code); }
}

/** A request timeout only ends this request, never server execution. POSTs are not retried. */
export async function request<T = unknown>(url: string, init: RequestInit = {}): Promise<T> {
  const deadline = AbortSignal.timeout(15_000);
  const controller = new AbortController();
  const onCallerAbort = () => controller.abort(init.signal?.reason);
  const onTimeout = () => controller.abort(deadline.reason);
  init.signal?.addEventListener("abort", onCallerAbort, { once: true });
  deadline.addEventListener("abort", onTimeout, { once: true });
  if (init.signal?.aborted) onCallerAbort();
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  try {
    const response = await fetch(url, { ...init, headers, signal: controller.signal });
    let body: unknown;
    try { body = await response.json(); } catch {
      if (!response.ok) throw new HttpError(response.status);
      throw new ProtocolError();
    }
    if (!response.ok) {
      const detail = (body as { detail?: { code?: unknown } } | null)?.detail;
      throw new HttpError(response.status, typeof detail?.code === "string" ? detail.code : "http_error");
    }
    return body as T;
  } finally {
    init.signal?.removeEventListener("abort", onCallerAbort);
    deadline.removeEventListener("abort", onTimeout);
  }
}

export function errorText(error: unknown): string {
  const code = error instanceof HttpError || error instanceof ProtocolError ? error.code : "";
  if (code === "submission_unconfirmed") return "提交结果尚未确认，请先核对状态，不要重复发送。";
  if (code === "pending_execution") return "上次工作尚未完成，请先恢复执行。";
  if (code === "answer_required") return "请先回答 Livingbook 的问题，再继续当前任务。";
  if (code === "answer_conflict") return "这个问题已保存了另一份回答，请核对状态。";
  if (code === "question_closed") return "这个问题已结束或不再属于当前任务，请核对状态。";
  if (code === "invalid_answers") return "请完整回答本组问题后再提交。";
  if (code === "feedback_unsynced") return "学习记录尚未同步，请同步成功后再提交。";
  if (code === "feedback_source_changed" || code === "version_conflict") return "书本或章节版本已变化，请核对最新目录后再试。";
  if (code === "working_copy_changed") return "书稿与已保存的章节不一致。请先通过对话检查并处理现有书稿，再生成下一章。";
  if (code === "revision_conflict") return "目标已发生变化，请刷新后重新编辑。";
  if (code === "workspace_unavailable") return "书稿暂时不可用，已保存的章节仍可阅读。";
  if (code === "invalid_chapter") return "这一章暂时无法显示，章节结构校验未通过。";
  if (error instanceof HttpError && error.status === 503) return "执行服务暂不可用，你仍可阅读已保存的内容。";
  if (error instanceof HttpError && error.status === 409) return "当前操作有冲突，请核对执行状态后重试。";
  if (error instanceof HttpError && error.status === 404) return "未找到这份内容，请刷新书架。";
  return "暂时无法完成操作，请检查连接后重试。";
}
