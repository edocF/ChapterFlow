import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ChapterImage } from "./ChapterImage";

describe("ChapterImage", () => {
  it("keeps instructional context visible when the image cannot load", () => {
    render(
      <ChapterImage
        src="https://images.example.com/supply-curve.jpg"
        alt="价格上升时沿需求曲线向左上方移动"
        caption="价格变化不会让曲线本身移动。"
        attribution="示意图 · ChapterFlow"
        aspect="wide"
      />,
    );

    fireEvent.error(screen.getByRole("img"));

    expect(screen.getByRole("img", { name: "价格上升时沿需求曲线向左上方移动" })).toHaveTextContent(
      "价格上升时沿需求曲线向左上方移动",
    );
    expect(screen.getByText("价格变化不会让曲线本身移动。")).toBeInTheDocument();
    expect(screen.getByText("示意图 · ChapterFlow")).toBeInTheDocument();
  });
});
