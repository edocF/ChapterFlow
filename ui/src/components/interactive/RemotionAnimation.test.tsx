import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { RemotionAnimation } from "./RemotionAnimation";

describe("RemotionAnimation", () => {
  it("renders title, scene summary badge, and Remotion Player stage", () => {
    render(
      <RemotionAnimation
        interaction_id="anim_loop"
        title="Event Loop Walkthrough"
        description="Frame-driven animation of ready queue turns."
        fps={30}
        width={960}
        height={540}
        style="terminal"
        scenes={[
          {
            id: "s1",
            title: "1. Ready Queue",
            duration_frames: 90,
            transition: "fade",
            caption: "Callbacks run one per tick.",
            elements: [
              { id: "h1", kind: "heading", content: "FIFO Ready Queue", enter_frame: 0, motion: "slide_up", tone: "accent" },
              { id: "b1", kind: "box", content: "Task A -> Task B", enter_frame: 15, motion: "scale_spring", tone: "success" },
            ],
          },
        ]}
      />,
    );

    expect(screen.getByText("Event Loop Walkthrough")).toBeInTheDocument();
    expect(screen.getByText(/Remotion · 1 幕 · 3\.0s/)).toBeInTheDocument();
  });
});
