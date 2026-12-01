import { createContext, useContext, type ReactNode } from "react";
import type { ReadingApi } from "./types";

const ReadingContext = createContext<ReadingApi | null>(null);

export function ReadingSessionProvider({ value, children }: { value: ReadingApi; children: ReactNode }) {
  return <ReadingContext.Provider value={value}>{children}</ReadingContext.Provider>;
}

export function useReadingSession() {
  const value = useContext(ReadingContext);
  if (!value) throw new Error("阅读面板必须放在 ReadingSessionProvider 中。");
  return value;
}

export function useOptionalReadingSession() {
  return useContext(ReadingContext);
}
