import type { LearningEvent } from "./learning-events";

const EVENT_KEY = "chapterflow.learning-events";
const DRAFT_PREFIX = "chapterflow.draft:";

function readJson<T>(storage: Storage, key: string, fallback: T): T {
  const raw = storage.getItem(key);
  if (raw === null) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    storage.removeItem(key);
    return fallback;
  }
}

export function createEventStore(storage: Storage = localStorage) {
  return {
    append(event: LearningEvent) {
      const events = this.list();
      storage.setItem(EVENT_KEY, JSON.stringify([...events, event]));
    },
    list(): LearningEvent[] {
      const parsed = readJson<unknown>(storage, EVENT_KEY, []);
      if (!Array.isArray(parsed)) {
        storage.removeItem(EVENT_KEY);
        return [];
      }
      return parsed as LearningEvent[];
    },
    clear() {
      storage.removeItem(EVENT_KEY);
    },
  };
}

export function createDraftStore(storage: Storage = localStorage) {
  return {
    load<T>(key: string): T | null {
      return readJson<T | null>(storage, `${DRAFT_PREFIX}${key}`, null);
    },
    save(key: string, value: unknown) {
      storage.setItem(`${DRAFT_PREFIX}${key}`, JSON.stringify(value));
    },
    remove(key: string) {
      storage.removeItem(`${DRAFT_PREFIX}${key}`);
    },
  };
}

export const eventStore = createEventStore();
export const draftStore = createDraftStore();
