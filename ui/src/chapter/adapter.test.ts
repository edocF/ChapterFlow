import { describe, expect, it } from "vitest";
import { parseChapterPackage } from "./adapter";

function validPackage(): Record<string, any> {
  return {
    schema_version: "chapter-package-v1",
    chapter_id: "chapter-01",
    version: 1,
    title: "理解供需变化",
    learning_goal: "区分沿曲线移动与曲线移动",
    estimated_minutes: 22,
    render_spec: {
      root: "chapter-root",
      elements: {
        "chapter-root": {
          type: "ChapterRoot",
          props: {},
          children: ["section-1"],
        },
        "section-1": {
          type: "Section",
          props: { title: "先区分两个动作", purpose: "建立判断框架" },
          children: ["text-1"],
        },
        "text-1": {
          type: "RichText",
          props: { content: "价格变化会让我们沿着原有曲线移动。" },
          children: [],
        },
      },
    },
    assessment: {},
    sources: [],
    handoff: {
      summary: "已经建立两个变化的区分。",
      next_focus: "在新情境中应用判断框架。",
    },
  };
}

describe("parseChapterPackage", () => {
  it("returns a renderable chapter when package and catalog props are valid", () => {
    const result = parseChapterPackage(validPackage());

    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.chapter.chapter_id).toBe("chapter-01");
      expect(result.renderSpec.root).toBe("chapter-root");
    }
  });

  it("rejects an element type outside the ChapterFlow catalog", () => {
    const input = validPackage();
    input.render_spec.elements["text-1"].type = "RawHtml";

    const result = parseChapterPackage(input);

    expect(result).toMatchObject({
      ok: false,
      issues: [{ path: "render_spec.elements.text-1.type", code: "unknown_component" }],
    });
  });

  it("rejects props that do not satisfy the registered component schema", () => {
    const input = validPackage();
    input.render_spec.elements["section-1"].props = {
      title: 42,
      purpose: "建立判断框架",
    } as never;

    const result = parseChapterPackage(input);

    expect(result).toMatchObject({
      ok: false,
      issues: [{ path: "render_spec.elements.section-1.props.title", code: "invalid_props" }],
    });
  });

  it("rejects a child reference that is not present", () => {
    const input = validPackage();
    input.render_spec.elements["section-1"].children.push("missing-element");

    const result = parseChapterPackage(input);

    expect(result).toMatchObject({
      ok: false,
      issues: [{ path: "render_spec.elements.section-1.children", code: "missing_child" }],
    });
  });

  it("rejects circular element children", () => {
    const input = validPackage();
    input.render_spec.elements["text-1"].children.push("section-1");

    const result = parseChapterPackage(input);

    expect(result).toMatchObject({
      ok: false,
      issues: [{ path: "render_spec.elements.text-1.children", code: "circular_children" }],
    });
  });

  it("requires the root element to be ChapterRoot", () => {
    const input = validPackage();
    input.render_spec.elements["chapter-root"].type = "Section";
    input.render_spec.elements["chapter-root"].props = { title: "错误根节点" };

    const result = parseChapterPackage(input);

    expect(result).toMatchObject({
      ok: false,
      issues: [{ path: "render_spec.root", code: "invalid_root_type" }],
    });
  });

  it("keeps answer keys out of renderer props", () => {
    const input = validPackage();
    input.render_spec.elements["question-1"] = {
      type: "ChoiceQuestion",
      props: {
        prompt: "收入上升属于哪一种变化？",
        selection: "single",
        options: [
          { id: "a", label: "沿曲线移动" },
          { id: "b", label: "曲线移动" },
        ],
        interaction_id: "interaction-01",
        correctAnswer: "b",
      },
      children: [],
    };
    input.render_spec.elements["chapter-root"].children.push("question-1");

    const result = parseChapterPackage(input);

    expect(result).toMatchObject({
      ok: false,
      issues: [{
        path: "render_spec.elements.question-1.props.correctAnswer",
        code: "protected_assessment_data",
      }],
    });
  });
});
