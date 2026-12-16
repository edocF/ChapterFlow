import { appendEvents, type EventReceipt } from "../services/book-service";
import { ProtocolError } from "../services/http";
import { isLearningEventType, type LearningEvent, type LearningEventBatchInput } from "./learning-events";

type Sender = (book: string, batch: LearningEventBatchInput) => Promise<EventReceipt>;
const prefix = (book: string) => `chapterflow.book-events.${book}.`;

/** One key per immutable batch: acknowledging a batch cannot delete a different tab's new work. */
export function createBookEventQueue(storage: Storage = localStorage, send: Sender = appendEvents) {
  const flushing = new Map<string, Promise<void>>();
  const list = (book: string): Array<{ key: string; created: number; batch: LearningEventBatchInput }> => {
    const rows = [];
    for (let index = 0; index < storage.length; index++) {
      const key = storage.key(index);
      if (!key?.startsWith(prefix(book))) continue;
      const row = JSON.parse(storage.getItem(key) ?? "null");
      if (!row || !row.batch || !Array.isArray(row.batch.events) || typeof row.batch.input_id !== "string") throw new ProtocolError("invalid_queue");
      rows.push({ key, ...row } as { key: string; created: number; batch: LearningEventBatchInput });
    }
    return rows.sort((a, b) => a.created - b.created || a.key.localeCompare(b.key));
  };
  return {
    list,
    enqueue(book: string, events: LearningEvent[]) {
      if (!/^[a-f0-9]{32}$/.test(book) || !events.length || events.length > 100 || events.some((item) => !isLearningEventType(item.type))) throw new ProtocolError("invalid_event");
      for (const item of events) {
        const payload = JSON.stringify(item.payload, (_key, value) => { if (typeof value === "number" && !Number.isFinite(value)) throw new ProtocolError("invalid_event"); return value; });
        if (new TextEncoder().encode(payload).length > 8192) throw new ProtocolError("invalid_event");
      }
      const batch = { input_id: crypto.randomUUID(), events };
      storage.setItem(prefix(book) + batch.input_id, JSON.stringify({ created: Date.now(), batch }));
      return batch.input_id;
    },
    flush(book: string): Promise<void> {
      const existing = flushing.get(book);
      if (existing) return existing;
      const run = (async () => {
        while (list(book).length) {
          const row = list(book)[0];
          const ack = await send(book, row.batch);
          const ids = row.batch.events.map((item) => item.event_id);
          if (ack.input_id !== row.batch.input_id || ack.accepted_event_ids.length !== ids.length || ids.some((id) => !ack.accepted_event_ids.includes(id))) throw new ProtocolError("invalid_receipt");
          storage.removeItem(row.key);
        }
      })().finally(() => flushing.delete(book));
      flushing.set(book, run);
      return run;
    },
  };
}
