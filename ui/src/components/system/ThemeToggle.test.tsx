import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ThemeToggle } from "./ThemeToggle";

describe("ThemeToggle", () => {
  it("falls back to the system theme when storage is corrupt", () => {
    localStorage.setItem("chapterflow-theme", "neon");

    render(<ThemeToggle />);

    expect(screen.getByRole("button", { name: "主题：跟随系统" })).toBeInTheDocument();
    expect(document.documentElement).toHaveAttribute("data-theme", "system");
  });

  it("cycles through explicit themes and persists the choice", async () => {
    const user = userEvent.setup();
    render(<ThemeToggle />);

    await user.click(screen.getByRole("button", { name: "主题：跟随系统" }));
    expect(screen.getByRole("button", { name: "主题：浅色" })).toBeInTheDocument();
    expect(localStorage.getItem("chapterflow-theme")).toBe("light");
    expect(document.documentElement).toHaveAttribute("data-theme", "light");

    await user.click(screen.getByRole("button", { name: "主题：浅色" }));
    expect(screen.getByRole("button", { name: "主题：深色" })).toBeInTheDocument();
    expect(localStorage.getItem("chapterflow-theme")).toBe("dark");
  });
});
