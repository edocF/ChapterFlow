import { parseChapterPackage } from "../chapter/adapter";
import { demoTasks, type DemoTask, type RoadmapNode } from "../app/sample-data";

const STORAGE_KEY = "chapterflow.custom-books.v1";

export type NewBookInput = {
  topic: string;
  goal: string;
  basis: string;
};

let customBooks: DemoTask[] = readCustomBooks();

function readCustomBooks() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.map(reviveBook).filter((book): book is DemoTask => Boolean(book));
  } catch {
    localStorage.removeItem(STORAGE_KEY);
    return [];
  }
}

function reviveBook(value: unknown): DemoTask | null {
  if (!value || typeof value !== "object") return null;
  const book = value as DemoTask;
  if (typeof book.id !== "string" || typeof book.title !== "string" || !book.chapters?.[0]) return null;
  const parsed = parseChapterPackage(book.chapters[0].chapter);
  if (!parsed.ok) return null;
  return {
    ...book,
    chapters: [{ ...book.chapters[0], chapter: parsed.chapter }],
  };
}

function persist() {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(customBooks));
}

export function allTasks() {
  return [...demoTasks, ...customBooks];
}

export function findTask(taskId: string) {
  return allTasks().find((task) => task.id === taskId) ?? demoTasks[0];
}

export function createCustomBook(input: NewBookInput) {
  const topic = input.topic.trim();
  const goal = input.goal.trim();
  const basis = input.basis.trim() || "还没有写出现有基础，这一章从最前面的判断开始。";
  const id = `book-${crypto.randomUUID().slice(0, 8)}`;
  const chapterId = `${id}-ch1`;
  const roadmap: RoadmapNode[] = [{
    id: `${id}-node`,
    title: "建立第一套判断",
    description: topic,
    contentStatus: "已讲解",
    masteryStatus: "学习中",
    evidence: "这本书刚放上书架。",
    current: true,
  }];
  const parsed = parseChapterPackage({
    schema_version: "chapter-package-v1",
    chapter_id: chapterId,
    version: 1,
    title: `${topic}的第一章`,
    learning_goal: goal,
    estimated_minutes: 22,
    render_spec: {
      root: "root",
      elements: {
        root: { type: "ChapterRoot", props: {}, children: ["section"] },
        section: {
          type: "Section",
          props: { title: "先从你现在的位置开始", purpose: "把目标和已有基础放在同一页" },
          children: ["text"],
        },
        text: {
          type: "RichText",
          props: {
            content: `你想学的是「${topic}」。学完之后，希望能够：${goal}\n\n目前的基础是：${basis}\n\n这一章先把目标说清楚。读的时候可以在右边问陪读，想调整写法就在原文旁给作者留一句。`,
          },
          children: [],
        },
      },
    },
    assessment: {},
    sources: [],
    handoff: { summary: `开始学习${topic}。`, next_focus: goal },
  });
  if (!parsed.ok) {
    throw new Error(parsed.issues.map((issue) => issue.message).join("；"));
  }
  const book: DemoTask = {
    id,
    title: topic,
    switchLabel: topic,
    chapters: [{
      chapter: parsed.chapter,
      assessment: {},
      number: 1,
      bridge: basis,
      nodeId: roadmap[0].id,
    }],
    roadmap,
    nextChapterId: chapterId,
    nextReason: "下一章按你的目标和这一章的反馈来写。",
    nextAction: "先读完这一章，再决定要补什么",
    nextOutline: [
      "把目标和现有基础对齐",
      "用一个小例子走通判断",
      "留一道可以自己做的练习",
    ],
  };
  customBooks = [...customBooks, book];
  persist();
  return book;
}
