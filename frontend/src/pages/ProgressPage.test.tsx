import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { sampleRoadmap } from "../app/sample-data";
import { ProgressPage } from "./ProgressPage";

describe("ProgressPage", () => {
  it("keeps content coverage separate from learner mastery", () => {
    render(<ProgressPage roadmap={sampleRoadmap} />);

    expect(screen.getByRole("heading", { name: "学习路线" })).toBeInTheDocument();
    expect(screen.getByText("已练习", { selector: ".status-value" })).toBeInTheDocument();
    expect(screen.getByText("基本掌握", { selector: ".status-value" })).toBeInTheDocument();
    expect(screen.getByText("下一章为什么这样安排")).toBeInTheDocument();
  });
});
