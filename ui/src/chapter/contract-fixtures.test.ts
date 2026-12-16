import { describe, expect, it } from "vitest";
import { parseChapterPackage } from "./adapter";

const fixtures = import.meta.glob("../../../contracts/fixtures/chapters/*.json", { eager: true, import: "default" });

describe("shared chapter contract", () => {
  for (const [path, input] of Object.entries(fixtures)) {
    it(path.split("/").at(-1)!, () => {
      expect(parseChapterPackage(input).ok).toBe(path.split("/").at(-1)!.startsWith("valid-"));
    });
  }
});
