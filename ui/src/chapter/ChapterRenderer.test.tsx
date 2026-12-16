import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { parseChapterPackage } from "./adapter";
import { ChapterRenderer } from "./ChapterRenderer";

describe("ChapterRenderer", () => {
  it("renders a validated chapter through the ChapterFlow registry", () => {
    const parsed = parseChapterPackage({
      schema_version: "chapter-package-v1",
      chapter_id: "chapter-01",
      version: 1,
      title: "理解供需变化",
      learning_goal: "区分沿曲线移动与曲线移动",
      estimated_minutes: 22,
      render_spec: {
        root: "root",
        elements: {
          root: { type: "ChapterRoot", props: {}, children: ["section"] },
          section: {
            type: "Section",
            props: { title: "先区分两个动作", purpose: "建立判断框架" },
            children: ["text", "example", "illustration"],
          },
          text: {
            type: "RichText",
            props: { content: "价格变化会让我们沿着原有曲线移动。" },
            children: [],
          },
          example: {
            type: "Example",
            props: {
              title: "咖啡价格上涨",
              body: "观察消费者购买量怎样变化。",
              kind: "application",
            },
            children: [],
          },
          illustration: {
            type: "Image",
            props: {
              src: "https://images.example.org/supply.svg",
              alt: "供需曲线示意图",
              attribution: "Alex · CC BY 4.0",
            },
            children: [],
          },
        },
      },
      assessment: {},
      sources: [],
      handoff: { summary: "完成区分。", next_focus: "迁移应用。" },
    });

    if (!parsed.ok) throw new Error("fixture should be valid");

    render(
      <ChapterRenderer
        chapter={parsed.chapter}
        assessment={{}}
        onEvent={vi.fn()}
      />,
    );

    expect(screen.getByRole("heading", { level: 1, name: "理解供需变化" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "先区分两个动作" })).toBeInTheDocument();
    expect(screen.getByText("价格变化会让我们沿着原有曲线移动。")).toBeInTheDocument();
    expect(screen.getByText("咖啡价格上涨")).toBeInTheDocument();
    expect(screen.getByText("观察消费者购买量怎样变化。")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "供需曲线示意图" })).toHaveAttribute("src", "https://images.example.org/supply.svg");
    expect(screen.getByText("Alex · CC BY 4.0")).toBeInTheDocument();
  });

  it("shows a safe error state rather than mounting an invalid package", () => {
    render(
      <ChapterRenderer
        chapter={{ title: "坏章节" } as never}
        assessment={{}}
        onEvent={vi.fn()}
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent("这一章暂时无法显示");
  });
});
