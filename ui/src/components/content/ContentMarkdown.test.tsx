import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { Callout } from "./Callout";
import { Concept } from "./Concept";
import { Example } from "./Example";
import { Formula } from "./Formula";

it("renders Formula using KaTeX display math", () => {
  const view = render(<Formula latex="\\frac{1}{n}\\sum_{i=1}^n x_i" label="均值公式" />);
  expect(view.container.querySelector(".katex")).not.toBeNull();
  expect(screen.getByText("均值公式")).toBeInTheDocument();
});

it("renders Markdown, line breaks, and inline math inside Concept, Example, and Callout", () => {
  const view = render(
    <div>
      <Concept title="事件循环" body={"第一行\n第二行，包含 **重点** 与 $O(1)$"} />
      <Example title="成本账" body={"- 噪声成本\n- 漏报成本"} kind="application" />
      <Callout tone="tip" title="提示" body={"注意 `streak` 与公式 \\(x > 0\\)"} />
    </div>,
  );
  expect(view.container.querySelectorAll("br").length).toBeGreaterThanOrEqual(1);
  expect(screen.getByText("重点").tagName).toBe("STRONG");
  expect(screen.getByText("噪声成本")).toBeInTheDocument();
  expect(screen.getByText("streak").tagName).toBe("CODE");
  expect(view.container.querySelectorAll(".katex").length).toBeGreaterThanOrEqual(2);
});
