import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it } from "vitest";
import { InteractiveDemo } from "./InteractiveDemo";

afterEach(() => {
  delete document.documentElement.dataset.theme;
});

it("starts authored HTML code in an opaque sandbox only on request and can stop it", async () => {
  const view = render(<InteractiveDemo title="任务调度" html='<input type="range" aria-label="延迟" />' css="body{color:navy}" javascript='document.querySelector("input").oninput=()=>{}' />);
  expect(view.container.querySelector("iframe")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "启动交互" }));
  const frame = screen.getByTitle("任务调度") as HTMLIFrameElement;
  expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
  expect(frame.srcdoc).toContain("connect-src 'none'");
  expect(frame.srcdoc).toContain('<input type="range"');
  await userEvent.click(screen.getByRole("button", { name: "停止交互" }));
  expect(view.container.querySelector("iframe")).toBeNull();
});

it("keeps script/style terminators inside authored strings and requires starting changed source", async () => {
  const view = render(<InteractiveDemo title="闭合标签" html="<p id='out'></p>" javascript={'document.getElementById("out").textContent="</script><p>文本</p>";'} css={'p::after{content:"</style>"}'} />);
  await userEvent.click(screen.getByRole("button", { name: "启动交互" }));
  const frame = screen.getByTitle("闭合标签") as HTMLIFrameElement;
  expect(frame.srcdoc).toContain('<\\/script><p>文本</p>');
  expect(frame.srcdoc).toContain('<\\/style>');
  view.rerender(<InteractiveDemo title="闭合标签" html="<p>已更新</p>" />);
  expect(view.container.querySelector("iframe")).toBeNull();
});

it("injects light/dark theme tokens and updates the running iframe when theme changes", async () => {
  document.documentElement.dataset.theme = "light";
  render(<InteractiveDemo title="主题联动" html="<div class='box'>hello</div>" />);
  await userEvent.click(screen.getByRole("button", { name: "启动交互" }));
  let frame = screen.getByTitle("主题联动") as HTMLIFrameElement;
  expect(frame.srcdoc).toContain('data-theme="light"');
  expect(frame.srcdoc).toContain("--bg-canvas:#ffffff");
  expect(frame.srcdoc).toContain("--text-primary:#161b22");

  await act(async () => {
    document.documentElement.dataset.theme = "dark";
    await new Promise((r) => setTimeout(r, 0));
  });
  frame = screen.getByTitle("主题联动") as HTMLIFrameElement;
  expect(frame.srcdoc).toContain('data-theme="dark"');
  expect(frame.srcdoc).toContain("--bg-canvas:#181d24");
  expect(frame.srcdoc).toContain("--text-primary:#edf1f5");
});
