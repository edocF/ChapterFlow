import { afterEach, expect, it, vi } from "vitest";
import { createBookEventQueue } from "./book-event-queue";
import { bookId } from "../test/transport-fakes";
import type { LearningEvent } from "./learning-events";

const event = (): LearningEvent => ({ event_id: crypto.randomUUID(), occurred_at: "2026-12-03T00:00:00Z", type: "answer_submitted",
  chapter_id: "chapter", chapter_version: 1, interaction_id: "q1", attempt: 1, payload: { selected: ["a"] } });
afterEach(() => localStorage.clear());

it("keeps immutable batches after lost acknowledgments and replays their original identities", async () => {
  const sender = vi.fn().mockRejectedValueOnce(new TypeError("response lost")).mockImplementation(async (_book, batch) => ({ input_id: batch.input_id, accepted_event_ids: batch.events.map((item: LearningEvent) => item.event_id), inserted_count: 0, replayed: true }));
  const first = createBookEventQueue(localStorage, sender);
  const original = event();
  first.enqueue(bookId, [original]);
  original.payload = { changed: true };
  await expect(first.flush(bookId)).rejects.toThrow();
  const restored = createBookEventQueue(localStorage, sender);
  expect(restored.list(bookId)).toHaveLength(1);
  expect(restored.list("2".repeat(32))).toEqual([]);
  await restored.flush(bookId);
  expect(sender.mock.calls[0][1]).toEqual(sender.mock.calls[1][1]);
  expect(sender.mock.calls[1][1].events[0].chapter_version).toBe(1);
  expect(restored.list(bookId)).toEqual([]);
});

it("never removes a batch on a false receipt, conflict or storage failure", async () => {
  const queue = createBookEventQueue(localStorage, vi.fn().mockResolvedValue({ input_id: "wrong", accepted_event_ids: [] }));
  queue.enqueue(bookId, [event()]);
  await expect(queue.flush(bookId)).rejects.toThrow();
  expect(queue.list(bookId)).toHaveLength(1);
  expect(() => queue.enqueue(bookId, [{ ...event(), type: "answer_changed" } as never])).toThrow();
  const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("quota"); });
  expect(() => queue.enqueue(bookId, [event()])).toThrow("quota");
  spy.mockRestore();
});
