import { describe, expect, it } from "vitest";
import { createLearningEvent, isLearningEventType } from "./learning-events";
import { createDraftStore, createEventStore } from "./event-store";

class MemoryStorage implements Storage {
  private values = new Map<string, string>();
  get length() { return this.values.size; }
  clear() { this.values.clear(); }
  getItem(key: string) { return this.values.get(key) ?? null; }
  key(index: number) { return [...this.values.keys()][index] ?? null; }
  removeItem(key: string) { this.values.delete(key); }
  setItem(key: string, value: string) { this.values.set(key, value); }
}

describe("learning event storage", () => {
  it("creates complete, unique evidence events", () => {
    const input = {
      type: "answer_submitted" as const,
      chapterId: "chapter-01",
      chapterVersion: 3,
      interactionId: "question-01",
      attempt: 1,
      payload: { selected: ["b"] },
    };

    const first = createLearningEvent(input);
    const second = createLearningEvent(input);

    expect(first.event_id).not.toBe(second.event_id);
    expect(Number.isNaN(Date.parse(first.occurred_at))).toBe(false);
    expect(first).toMatchObject({
      type: "answer_submitted",
      chapter_id: "chapter-01",
      chapter_version: 3,
      interaction_id: "question-01",
      attempt: 1,
      payload: { selected: ["b"] },
    });
  });

  it("preserves event order and isolates corrupt persisted data", () => {
    const storage = new MemoryStorage();
    const store = createEventStore(storage);
    const first = createLearningEvent({
      type: "hint_opened",
      chapterId: "chapter",
      chapterVersion: 1,
      interactionId: "hint",
      attempt: 1,
      payload: {},
    });
    const second = { ...first, event_id: "second", type: "retry_started" as const };

    store.append(first);
    store.append(second);
    expect(store.list().map((event) => event.event_id)).toEqual([first.event_id, "second"]);

    storage.setItem("chapterflow.learning-events", "{not-json");
    expect(store.list()).toEqual([]);
    expect(storage.getItem("chapterflow.learning-events")).toBeNull();
  });

  it("keeps chapter events free of interaction-only fields", () => {
    const event = createLearningEvent({
      type: "chapter_completed",
      chapterId: "chapter-01",
      chapterVersion: 1,
      payload: {},
    });

    expect(event).not.toHaveProperty("interaction_id");
    expect(event).not.toHaveProperty("attempt");
  });

  it("does not expose local evaluation events as shared learning events", () => {
    expect(isLearningEventType("answer_submitted")).toBe(true);
    expect(isLearningEventType("answer_evaluated")).toBe(false);
    expect(isLearningEventType("answer_changed")).toBe(false);
  });

  it("restores drafts and drops only the corrupt draft", () => {
    const storage = new MemoryStorage();
    const drafts = createDraftStore(storage);

    drafts.save("chapter-01:question-01", { selected: ["b"] });
    expect(drafts.load("chapter-01:question-01")).toEqual({ selected: ["b"] });

    storage.setItem("chapterflow.draft:broken", "not-json");
    expect(drafts.load("broken")).toBeNull();
    expect(drafts.load("chapter-01:question-01")).toEqual({ selected: ["b"] });
  });
});
