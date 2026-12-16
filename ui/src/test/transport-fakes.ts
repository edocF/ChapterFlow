export class FakeEvents {
  static instances: FakeEvents[] = [];
  readyState = 1;
  onerror: (() => void) | null = null;
  onopen: (() => void) | null = null;
  listeners = new Map<string, (event: { data: string }) => void>();
  constructor(public url: string) { FakeEvents.instances.push(this); }
  addEventListener(name: string, callback: (event: { data: string }) => void) { this.listeners.set(name, callback); }
  close() { this.readyState = 2; }
  receive(name: string, data: unknown) { this.listeners.get(name)?.({ data: JSON.stringify(data) }); }
}
export const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
export const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
export const bookId = "1".repeat(32);
export const book = { book_id: bookId, session_key: `livingbook:${bookId}`, title: "异步入门", book_revision: 0,
  chapters: [], goal: "理解异步", goal_revision: "a".repeat(64), roadmap: "路线说明", roadmap_revision: "b".repeat(64), nodes: [], warnings: [] };
export const turn = (status = "running", result: string | null = null) => ({ turn_id: "turn-1", session_key: book.session_key, status, result });
export const messagePage = { messages: [], next_before: null };
export const chapter = { schema_version: "chapter-package-v1", chapter_id: "c".repeat(32), version: 1,
  title: "理解事件循环", learning_goal: "解释任务如何交替执行", estimated_minutes: 5, sources: [],
  handoff: { summary: "建立调度直觉", next_focus: "理解 await" }, assessment: { q1: { kind: "choice", correct_option_ids: ["a"], explanation: "网络请求可能等待外部响应。" } },
  render_spec: { root: "root", elements: {
    root: { type: "ChapterRoot", props: {}, children: ["intro", "choice"] },
    intro: { type: "RichText", props: { content: "从等待网络响应开始。" }, children: [] },
    choice: { type: "ChoiceQuestion", props: { interaction_id: "q1", prompt: "哪种情况会等待？", selection: "single", options: [{ id: "a", label: "网络请求" }, { id: "b", label: "加法" }] }, children: [] },
  } } };
export const chapterSummary = { source_key: "01", chapter_id: chapter.chapter_id, version: chapter.version, title: chapter.title,
  learning_goal: chapter.learning_goal, estimated_minutes: chapter.estimated_minutes };
