"""Isolated Playwright render worker for Stage 3B components and Stage 5 full chapters."""

from __future__ import annotations

import asyncio
import html
import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from chapterflow.authoring.models import InteractiveArtifact

_RENDER_ORIGIN = "https://render.invalid/"
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BUNDLE_SCRIPT = _REPO_ROOT / "checks" / "book_eval" / "bundle.cjs"
_EXCALIDRAW_TEMPLATE = (
    _REPO_ROOT
    / "chapterflow"
    / "skills"
    / "excalidraw-diagram-skill"
    / "references"
    / "render_template.html"
)


def _import_async_playwright() -> Any:
    """Import playwright.async_api, falling back to `.chapterflow/eval_deps` when present."""
    try:
        from playwright.async_api import async_playwright  # type: ignore[import-not-found]

        return async_playwright
    except ModuleNotFoundError:
        for candidate in (
            _REPO_ROOT / ".chapterflow" / "eval_deps",
            Path.cwd() / ".chapterflow" / "eval_deps",
        ):
            if candidate.is_dir():
                text = str(candidate.resolve())
                if text not in sys.path:
                    sys.path.insert(0, text)
        from playwright.async_api import async_playwright  # type: ignore[import-not-found]

        return async_playwright
_IFRAME_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; connect-src 'none'; frame-src 'none'; worker-src 'none'; "
    "object-src 'none'; base-uri 'none'; form-action 'none'"
)
_HARNESS_CSP = (
    "connect-src 'none'; object-src 'none'; base-uri 'none'; "
    "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:;"
)
_LIGHT_THEME_VARS = (
    "--bg-app:#f6f7f5;--bg-canvas:#ffffff;--bg-elevated:#f9faf8;--bg-inset:#f2f4f1;"
    "--bg-hover:#e5e8e3;--border-subtle:#e2e5e0;--border-strong:#cdd2ca;"
    "--text-primary:#161b22;--text-secondary:#4b5563;--text-tertiary:#717b86;"
    "--accent:#1e4d6b;--accent-hover:#163b53;--on-accent:#ffffff;"
    "--cf-bg:#ffffff;--cf-fg:#161b22;--cf-accent:#1e4d6b;--cf-border:#e2e5e0;"
)
_DARK_THEME_VARS = (
    "--bg-app:#101317;--bg-canvas:#181d24;--bg-elevated:#1e242d;--bg-inset:#13171d;"
    "--bg-hover:#262e39;--border-subtle:#262e38;--border-strong:#37414f;"
    "--text-primary:#edf1f5;--text-secondary:#9ca7b5;--text-tertiary:#6e7b8b;"
    "--accent:#6bb0d6;--accent-hover:#85c1e2;--on-accent:#0c141b;"
    "--cf-bg:#181d24;--cf-fg:#edf1f5;--cf-accent:#6bb0d6;--cf-border:#262e38;"
)


@dataclass
class RenderResult:
    """Visual and runtime telemetry output from an isolated browser render."""

    light_png: Path
    dark_png: Path
    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    interaction_events: list[dict[str, Any]] = field(default_factory=list)


def _safe_inline_json(value: Any) -> str:
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _wrap_simulator_srcdoc(raw_html: str) -> str:
    body_html = raw_html.strip() or "<div></div>"
    csp_meta = f'<meta http-equiv="Content-Security-Policy" content="{_IFRAME_CSP}">'
    if "<html" in body_html.lower():
        if "Content-Security-Policy" in body_html:
            return body_html
        lower = body_html.lower()
        head_idx = lower.find("<head>")
        if head_idx != -1:
            insert_at = head_idx + len("<head>")
            return f"{body_html[:insert_at]}{csp_meta}{body_html[insert_at:]}"
        return f"{csp_meta}{body_html}"

    return (
        "<!doctype html>"
        "<html><head>"
        '<meta charset="utf-8">'
        f"{csp_meta}"
        "<style>"
        f":root{{{_LIGHT_THEME_VARS}}}"
        "@media (prefers-color-scheme:dark){"
        f":root{{{_DARK_THEME_VARS}}}"
        "}"
        "html,body{margin:0;padding:12px;background:var(--cf-bg);color:var(--cf-fg);"
        "font-family:system-ui,-apple-system,sans-serif;}"
        "</style>"
        "</head>"
        f"<body>{body_html}</body>"
        "</html>"
    )


def build_simulator_harness_html(artifact: InteractiveArtifact) -> str:
    """Wrap simulator HTML/CSS/JS inside a sandboxed iframe with postMessage telemetry capture."""
    srcdoc_escaped = html.escape(_wrap_simulator_srcdoc(artifact.html or ""), quote=True)
    component_id_json = _safe_inline_json(artifact.component_id)
    title_text = html.escape(artifact.component_id)

    return (
        "<!doctype html>"
        '<html lang="en" data-theme="light">'
        "<head>"
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" '
        f'content="{_HARNESS_CSP}">'
        f"<title>Simulator Harness: {title_text}</title>"
        "<style>"
        f":root,:root[data-theme='light']{{{_LIGHT_THEME_VARS}}}"
        f":root[data-theme='dark']{{{_DARK_THEME_VARS}}}"
        "@media (prefers-color-scheme:dark){"
        f":root:not([data-theme='light']){{{_DARK_THEME_VARS}}}"
        "}"
        "body{margin:0;padding:16px;background:var(--cf-bg);color:var(--cf-fg);"
        "font-family:system-ui,-apple-system,sans-serif;}"
        ".cf-harness{max-width:840px;margin:0 auto;border:1px solid var(--cf-border);"
        "border-radius:10px;overflow:hidden;}"
        ".cf-toolbar{display:flex;justify-content:space-between;align-items:center;"
        "padding:8px 12px;border-bottom:1px solid var(--cf-border);font-size:13px;}"
        "#cf-theme-toggle{padding:4px 10px;border:1px solid var(--cf-border);"
        "border-radius:6px;background:transparent;color:var(--cf-fg);cursor:pointer;}"
        "#cf-simulator-frame{display:block;width:100%;min-height:640px;border:0;}"
        "</style>"
        "</head>"
        "<body>"
        '<main class="cf-harness">'
        '<div class="cf-toolbar">'
        f"<span>{title_text}</span>"
        '<button id="cf-theme-toggle" type="button">Toggle theme</button>'
        "</div>"
        f'<iframe id="cf-simulator-frame" name="cf-simulator-frame" '
        f'sandbox="allow-scripts" srcdoc="{srcdoc_escaped}"></iframe>'
        "</main>"
        "<script>"
        f"window.__cfComponentId = {component_id_json};"
        "window.__cfEvents = [];"
        "window.__cfSetTheme = function(theme) {"
        '  var next = theme === "dark" ? "dark" : "light";'
        '  document.documentElement.setAttribute("data-theme", next);'
        "};"
        'document.getElementById("cf-theme-toggle").addEventListener("click", function() {'
        '  var cur = document.documentElement.getAttribute("data-theme") || "light";'
        '  window.__cfSetTheme(cur === "dark" ? "light" : "dark");'
        "});"
        'window.addEventListener("message", function(event) {'
        "  var data = event && event.data;"
        '  if (!data || typeof data !== "object") return;'
        "  window.__cfEvents.push(data);"
        "});"
        "</script>"
        "</body>"
        "</html>"
    )


def build_animation_harness_html(artifact: InteractiveArtifact) -> str:
    """Build a local HTML preview harness for a declarative Remotion animation_spec."""
    spec = artifact.animation_spec if isinstance(artifact.animation_spec, dict) else {}
    component_id_json = _safe_inline_json(artifact.component_id)
    title_text = html.escape(artifact.component_id)
    raw_scenes = spec.get("scenes")
    scenes: list[Any] = raw_scenes if isinstance(raw_scenes, list) else []
    rendered_scenes: list[str] = []
    for idx, scene in enumerate(scenes, start=1):
        if not isinstance(scene, dict):
            continue
        s_title = html.escape(str(scene.get("title") or f"Scene {idx}"))
        caption = html.escape(str(scene.get("caption") or ""))
        raw_elements = scene.get("elements")
        elements: list[Any] = raw_elements if isinstance(raw_elements, list) else []
        items = "".join(
            f"<li>{html.escape(str(el.get('content') or ''))}</li>"
            for el in elements
            if isinstance(el, dict) and str(el.get("content") or "").strip()
        )
        rendered_scenes.append(
            f'<section class="cf-anim-scene"><h3>{idx}. {s_title}</h3>'
            f"<ul>{items}</ul>"
            f"{f'<p>{caption}</p>' if caption else ''}</section>"
        )
    scenes_html = "".join(rendered_scenes) or "<p>No scenes</p>"
    return (
        "<!doctype html>"
        '<html lang="en" data-theme="light">'
        "<head>"
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="{_HARNESS_CSP}">'
        f"<title>Remotion Animation Harness: {title_text}</title>"
        "<style>"
        f":root,:root[data-theme='light']{{{_LIGHT_THEME_VARS}}}"
        f":root[data-theme='dark']{{{_DARK_THEME_VARS}}}"
        "body{margin:0;padding:16px;background:var(--cf-bg);color:var(--cf-fg);"
        "font-family:system-ui,-apple-system,sans-serif;}"
        ".cf-anim-scene{border:1px solid var(--cf-border);border-radius:8px;padding:12px;margin-bottom:10px;}"
        "</style></head>"
        "<body>"
        f'<main><button id="cf-play-anim" type="button">Play Animation</button>{scenes_html}</main>'
        "<script>"
        f"window.__cfComponentId = {component_id_json};"
        "window.__cfEvents = [];"
        "window.__cfSetTheme = function(t){document.documentElement.setAttribute('data-theme', t === 'dark' ? 'dark' : 'light');};"
        "document.getElementById('cf-play-anim').addEventListener('click', function(){"
        "  window.__cfEvents.push({type:'chapterflow:telemetry', interaction_id: window.__cfComponentId, payload:{action:'animation_played'}});"
        "});"
        "</script></body></html>"
    )


def build_scenario_harness_html(artifact: InteractiveArtifact) -> str:
    """Build a lightweight local HTML harness for a declarative scenario DSL."""
    dsl = artifact.scenario_dsl if isinstance(artifact.scenario_dsl, dict) else {}
    dsl_json = _safe_inline_json(dsl)
    component_id_json = _safe_inline_json(artifact.component_id)
    title_text = html.escape(artifact.component_id)

    raw_steps = dsl.get("steps")
    steps: list[Any] = raw_steps if isinstance(raw_steps, list) else []
    rendered_steps: list[str] = []
    for idx, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        step_id = html.escape(str(step.get("id") or f"step-{idx + 1}"))
        prompt_text = html.escape(str(step.get("prompt") or ""))
        raw_options = step.get("options")
        options: list[Any] = raw_options if isinstance(raw_options, list) else []
        buttons: list[str] = []
        for opt_idx, opt in enumerate(options):
            if not isinstance(opt, dict):
                continue
            opt_id = html.escape(str(opt.get("id") or f"opt-{opt_idx + 1}"))
            opt_label = html.escape(str(opt.get("label") or opt_id))
            buttons.append(
                f'<button type="button" class="cf-scenario-option" '
                f'data-step-id="{step_id}" data-option-id="{opt_id}">{opt_label}</button>'
            )
        rendered_steps.append(
            f'<section class="cf-scenario-step" data-step-id="{step_id}">'
            f"<p>{prompt_text}</p>"
            f'<div class="cf-options">{"".join(buttons)}</div>'
            "</section>"
        )
    steps_markup = "".join(rendered_steps) or "<p>No scenario steps defined.</p>"

    return (
        "<!doctype html>"
        '<html lang="en" data-theme="light">'
        "<head>"
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" '
        f'content="{_IFRAME_CSP}">'
        f"<title>Scenario Harness: {title_text}</title>"
        "<style>"
        f":root,:root[data-theme='light']{{{_LIGHT_THEME_VARS}}}"
        f":root[data-theme='dark']{{{_DARK_THEME_VARS}}}"
        "@media (prefers-color-scheme:dark){"
        f":root:not([data-theme='light']){{{_DARK_THEME_VARS}}}"
        "}"
        "body{margin:0;padding:16px;background:var(--cf-bg);color:var(--cf-fg);"
        "font-family:system-ui,-apple-system,sans-serif;}"
        ".cf-scenario{max-width:820px;margin:0 auto;padding:16px;border:1px solid var(--cf-border);"
        "border-radius:10px;}"
        ".cf-options{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;}"
        ".cf-scenario-option{padding:8px 12px;border:1px solid var(--cf-accent);border-radius:6px;"
        "background:transparent;color:var(--cf-fg);cursor:pointer;}"
        "#cf-feedback{margin-top:12px;font-size:14px;}"
        "</style>"
        "</head>"
        "<body>"
        '<main class="cf-scenario">'
        f"<h2>{title_text}</h2>"
        f"{steps_markup}"
        '<div id="cf-feedback" role="status"></div>'
        "</main>"
        "<script>"
        f"window.__cfComponentId = {component_id_json};"
        f"window.__cfScenarioDsl = {dsl_json};"
        "window.__cfEvents = [];"
        "window.__cfSetTheme = function(theme) {"
        '  document.documentElement.setAttribute("data-theme", theme === "dark" ? "dark" : "light");'
        "};"
        'document.querySelectorAll(".cf-scenario-option").forEach(function(btn) {'
        '  btn.addEventListener("click", function() {'
        '    var stepId = btn.getAttribute("data-step-id");'
        '    var optionId = btn.getAttribute("data-option-id");'
        "    var ev = {"
        '      type: "chapterflow:telemetry",'
        "      interaction_id: window.__cfComponentId,"
        "      payload: { step_id: stepId, choice: optionId }"
        "    };"
        "    window.__cfEvents.push(ev);"
        '    window.parent.postMessage(ev, "*");'
        '    var fb = document.getElementById("cf-feedback");'
        '    if (fb) fb.textContent = "Selected: " + optionId;'
        "  });"
        "});"
        "</script>"
        "</body>"
        "</html>"
    )


def _default_ui_bundle_loader() -> dict[str, str]:
    output = subprocess.check_output(["node", str(_BUNDLE_SCRIPT)])
    loaded = json.loads(output)
    if not isinstance(loaded, dict):
        raise ValueError("UI bundle loader must return a dict of asset extensions to strings")
    return {str(k): str(v) for k, v in loaded.items()}


def _normalize_events(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    events: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict):
            events.append(dict(item))
    return events


async def _smoke_interact_in_scope(scope: Any) -> None:
    buttons = scope.locator("button")
    btn_count = min(await buttons.count(), 3)
    for idx in range(btn_count):
        btn = buttons.nth(idx)
        try:
            if await btn.is_visible() and await btn.is_enabled():
                await btn.click(timeout=1500)
        except Exception:
            continue

    inputs = scope.locator("input")
    inp_count = min(await inputs.count(), 3)
    for idx in range(inp_count):
        inp = inputs.nth(idx)
        try:
            if not (await inp.is_visible() and await inp.is_enabled()):
                continue
            input_type = (await inp.get_attribute("type") or "text").lower()
            if input_type in {"checkbox", "radio"}:
                await inp.click(timeout=1500)
            elif input_type in {"range", "number"}:
                await inp.fill("2", timeout=1500)
            else:
                await inp.fill("test", timeout=1500)
        except Exception:
            continue

    selects = scope.locator("select")
    sel_count = min(await selects.count(), 2)
    for idx in range(sel_count):
        sel = selects.nth(idx)
        try:
            if await sel.is_visible() and await sel.is_enabled():
                options = sel.locator("option")
                if await options.count() > 1:
                    val = await options.nth(1).get_attribute("value")
                    if val is not None:
                        await sel.select_option(val, timeout=1500)
        except Exception:
            continue


def _build_scenario_chapter_package(artifact: InteractiveArtifact) -> dict[str, Any]:
    dsl = artifact.scenario_dsl if isinstance(artifact.scenario_dsl, dict) else {}
    raw_steps = dsl.get("steps")
    steps_with_feedback: list[dict[str, Any]] = []
    if isinstance(raw_steps, list):
        for s_idx, raw_step in enumerate(raw_steps, start=1):
            if not isinstance(raw_step, dict):
                continue
            step_id = str(raw_step.get("id") or f"step_{s_idx}").strip() or f"step_{s_idx}"
            prompt = str(raw_step.get("prompt") or f"Step {s_idx}").strip() or f"Step {s_idx}"
            raw_options = raw_step.get("options")
            options: list[dict[str, Any]] = []
            if isinstance(raw_options, list):
                for o_idx, raw_opt in enumerate(raw_options, start=1):
                    if not isinstance(raw_opt, dict):
                        continue
                    opt_id = str(raw_opt.get("id") or f"opt_{o_idx}").strip() or f"opt_{o_idx}"
                    label = str(raw_opt.get("label") or opt_id).strip() or opt_id
                    opt_entry: dict[str, Any] = {
                        "id": opt_id,
                        "label": label,
                        "feedback": str(raw_opt.get("feedback") or ""),
                    }
                    next_state = raw_opt.get("next_state")
                    if isinstance(next_state, str) and next_state.strip():
                        opt_entry["next_state"] = next_state.strip()
                    options.append(opt_entry)
            if options:
                steps_with_feedback.append({"id": step_id, "prompt": prompt, "options": options})

    if not steps_with_feedback:
        steps_with_feedback = [
            {
                "id": "step_1",
                "prompt": (artifact.component_id or "Scenario").strip() or "Scenario",
                "options": [{"id": "opt_1", "label": "Continue", "feedback": ""}],
            }
        ]

    comp_id = (artifact.component_id or "scenario").strip() or "scenario"
    title = comp_id[:120]
    summary = str(dsl.get("summary") or "").strip()

    return {
        "schema_version": "chapter-package-v1",
        "chapter_id": f"preview-{comp_id}",
        "version": 1,
        "title": f"Preview: {title}",
        "learning_goal": "Verify scenario rendering",
        "estimated_minutes": 5,
        "sources": [],
        "handoff": {"summary": "Preview", "next_focus": "Next"},
        "assessment": {},
        "render_spec": {
            "root": "root",
            "elements": {
                "root": {"type": "ChapterRoot", "props": {}, "children": ["scenario"]},
                "scenario": {
                    "type": "ScenarioSandbox",
                    "props": {
                        "interaction_id": comp_id,
                        "title": title,
                        "steps": steps_with_feedback,
                        "summary": summary,
                    },
                    "children": [],
                },
            },
        },
    }


async def _collect_chapter_error(page: Any, page_errors: list[str]) -> None:
    err_locator = page.locator(".chapter-error")
    if not await err_locator.count():
        return
    detail = ""
    try:
        target = getattr(err_locator, "first", err_locator)
        text = await target.inner_text()
        if isinstance(text, str) and text.strip():
            detail = f": {text.strip()}"
    except Exception:
        detail = ""
    page_errors.append(f"ChapterRenderer rejected package (.chapter-error){detail}")


_UI_TELEMETRY_INIT_JS = (
    "() => {"
    " window.__cfEvents = window.__cfEvents || [];"
    " if (!window.__cfMessageBound) {"
    "  window.__cfMessageBound = true;"
    '  window.addEventListener("message", function(event) {'
    "   var data = event && event.data;"
    '   if (data && typeof data === "object") window.__cfEvents.push(data);'
    "  });"
    " }"
    "}"
)


class PlaywrightRenderWorker:
    """Runs isolated headless Chromium renders with external network requests aborted."""

    def __init__(
        self,
        *,
        browser_channel: str | None = None,
        viewport_width: int = 900,
        viewport_height: int = 1100,
        ui_bundle_loader: Callable[[], dict[str, str]] | None = None,
    ) -> None:
        self.browser_channel = (
            browser_channel if browser_channel is not None else (os.getenv("EVAL_BROWSER") or None)
        )
        self._resolved_channel: str | None = self.browser_channel
        self._channel_resolved: bool = self.browser_channel is not None
        self.viewport_width = viewport_width
        self.viewport_height = viewport_height
        self.ui_bundle_loader = ui_bundle_loader

    async def _launch_browser(self, driver: Any) -> Any:
        if self._channel_resolved:
            return await driver.chromium.launch(channel=self._resolved_channel)
        candidates: tuple[str | None, ...] = (None, "chrome", "msedge")
        last_error: Exception | None = None
        for channel in candidates:
            try:
                browser = await driver.chromium.launch(channel=channel)
                self._resolved_channel = channel
                self._channel_resolved = True
                return browser
            except Exception as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    async def _setup_isolated_page(
        self,
        browser: Any,
        *,
        color_scheme: str,
        html_body: str,
        console_errors: list[str],
        page_errors: list[str],
    ) -> tuple[Any, Any]:
        context = await browser.new_context(
            viewport={"width": self.viewport_width, "height": self.viewport_height},
            color_scheme=color_scheme,
        )
        page = await context.new_page()
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        await page.route("**/*", lambda route: route.abort())
        await page.route(
            _RENDER_ORIGIN,
            lambda route: route.fulfill(content_type="text/html", body=html_body),
        )
        await page.goto(_RENDER_ORIGIN)
        return context, page

    async def _render_excalidraw_diagram(
        self,
        artifact: InteractiveArtifact,
        out_dir: Path,
    ) -> RenderResult:
        """Render an Excalidraw diagram offline via the bundled local renderer."""
        async_playwright = _import_async_playwright()
        await asyncio.to_thread(out_dir.mkdir, parents=True, exist_ok=True)
        light_png = out_dir / "light.png"
        dark_png = out_dir / "dark.png"
        console_errors: list[str] = []
        page_errors: list[str] = []

        if not _EXCALIDRAW_TEMPLATE.is_file():
            page_errors.append(f"Missing local Excalidraw template: {_EXCALIDRAW_TEMPLATE}")
            return RenderResult(
                light_png=light_png,
                dark_png=dark_png,
                console_errors=console_errors,
                page_errors=page_errors,
            )

        payload = artifact.diagram_json or {}
        async with async_playwright() as driver:
            browser = await self._launch_browser(driver)
            try:
                ctx = await browser.new_context(
                    viewport={"width": 1600, "height": 1200},
                    device_scale_factor=2,
                )
                page = await ctx.new_page()
                page.on(
                    "console",
                    lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
                )
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                try:
                    await page.goto(_EXCALIDRAW_TEMPLATE.resolve().as_uri(), wait_until="load")
                    await page.wait_for_function("() => window.__moduleReady === true", timeout=15000)

                    light_res = await page.evaluate("(d) => window.renderDiagram(d)", payload)
                    if isinstance(light_res, dict) and not light_res.get("success", True):
                        page_errors.append(str(light_res.get("error") or "Excalidraw render failed"))
                    await page.wait_for_timeout(200)
                    svg_loc = page.locator("#root svg")
                    if await svg_loc.count() > 0:
                        await svg_loc.screenshot(path=light_png)
                    else:
                        await page.screenshot(path=light_png, full_page=True)

                    dark_payload = dict(payload)
                    dark_app_state = dict(dark_payload.get("appState") or {})
                    dark_app_state["exportWithDarkMode"] = True
                    dark_app_state["viewBackgroundColor"] = "#181d24"
                    dark_payload["appState"] = dark_app_state
                    await page.evaluate("(d) => window.renderDiagram(d)", dark_payload)
                    await page.wait_for_timeout(200)
                    if await svg_loc.count() > 0:
                        await svg_loc.screenshot(path=dark_png)
                    else:
                        await page.screenshot(path=dark_png, full_page=True)
                finally:
                    await ctx.close()
            finally:
                await browser.close()

        return RenderResult(
            light_png=light_png,
            dark_png=dark_png,
            console_errors=console_errors,
            page_errors=page_errors,
        )

    async def render_interactive(
        self,
        artifact: InteractiveArtifact,
        out_dir: Path,
    ) -> RenderResult:
        """Render a diagram, animation, simulator, or scenario in light/dark modes."""
        if artifact.kind == "diagram":
            return await self._render_excalidraw_diagram(artifact, out_dir)

        async_playwright = _import_async_playwright()

        await asyncio.to_thread(out_dir.mkdir, parents=True, exist_ok=True)
        light_png = out_dir / "light.png"
        dark_png = out_dir / "dark.png"
        console_errors: list[str] = []
        page_errors: list[str] = []
        interaction_events: list[dict[str, Any]] = []

        use_ui_bundle = artifact.kind == "scenario" and self.ui_bundle_loader is not None
        use_sandbox_iframe = artifact.kind == "simulator" or (
            artifact.kind == "animation" and bool(artifact.html and artifact.html.strip())
        )
        if use_ui_bundle:
            assert self.ui_bundle_loader is not None
            assets = await asyncio.to_thread(self.ui_bundle_loader)
            html_body = (
                '<!doctype html><html data-theme="light"><head><meta charset="utf-8"></head>'
                '<body><main id="root" style="width:800px;margin:auto"></main>'
                "<script>"
                "window.__cfEvents = [];"
                "window.__cfMessageBound = true;"
                'window.addEventListener("message", function(event) {'
                "  var data = event && event.data;"
                '  if (data && typeof data === "object") window.__cfEvents.push(data);'
                "});"
                "</script></body></html>"
            )
            scenario_pkg = _build_scenario_chapter_package(artifact)
        elif use_sandbox_iframe:
            assets = {}
            html_body = build_simulator_harness_html(artifact)
            scenario_pkg = None
        elif artifact.kind == "animation":
            assets = {}
            html_body = build_animation_harness_html(artifact)
            scenario_pkg = None
        else:
            assets = {}
            html_body = build_scenario_harness_html(artifact)
            scenario_pkg = None

        async with async_playwright() as driver:
            browser = await self._launch_browser(driver)
            try:
                ctx, page = await self._setup_isolated_page(
                    browser,
                    color_scheme="light",
                    html_body=html_body,
                    console_errors=console_errors,
                    page_errors=page_errors,
                )
                try:
                    if use_ui_bundle and scenario_pkg is not None:
                        await page.add_style_tag(
                            content=assets.get(".css", "") + "body{overflow:visible}"
                        )
                        await page.evaluate(_UI_TELEMETRY_INIT_JS)
                        await page.evaluate(assets.get(".js", ""))
                        await page.evaluate("(data)=>window.renderBook(data)", [scenario_pkg])
                        await page.wait_for_function(
                            "()=>document.querySelectorAll('.chapter-document,.chapter-error').length>=1"
                        )
                        await _collect_chapter_error(page, page_errors)
                    await page.evaluate("document.fonts.ready")
                    await page.screenshot(path=light_png, full_page=True, animations="disabled")

                    if use_sandbox_iframe:
                        frame = page.frame(name="cf-simulator-frame")
                        if frame is not None:
                            await _smoke_interact_in_scope(frame)
                        else:
                            await _smoke_interact_in_scope(page.frame_locator("#cf-simulator-frame"))
                    else:
                        await _smoke_interact_in_scope(page)

                    await page.wait_for_timeout(50)
                    raw_events = await page.evaluate("window.__cfEvents || []")
                    interaction_events = _normalize_events(raw_events)

                    await page.emulate_media(color_scheme="dark")
                    await page.evaluate(
                        "() => { "
                        "document.documentElement.setAttribute('data-theme', 'dark'); "
                        "if (window.__cfSetTheme) window.__cfSetTheme('dark'); "
                        "}"
                    )
                    await page.screenshot(path=dark_png, full_page=True, animations="disabled")
                finally:
                    await ctx.close()
            finally:
                await browser.close()

        return RenderResult(
            light_png=light_png,
            dark_png=dark_png,
            console_errors=console_errors,
            page_errors=page_errors,
            interaction_events=interaction_events,
        )

    async def render_chapter(
        self,
        chapter_package: dict[str, Any],
        out_dir: Path,
    ) -> RenderResult:
        """Render a full candidate chapter via the local UI bundle with network aborted."""
        async_playwright = _import_async_playwright()

        await asyncio.to_thread(out_dir.mkdir, parents=True, exist_ok=True)
        light_png = out_dir / "chapter_light.png"
        dark_png = out_dir / "chapter_dark.png"
        console_errors: list[str] = []
        page_errors: list[str] = []

        loader = self.ui_bundle_loader or _default_ui_bundle_loader
        assets = await asyncio.to_thread(loader)
        shell_html = (
            '<!doctype html><html data-theme="light"><head><meta charset="utf-8"></head>'
            '<body><main id="root" style="width:800px;margin:auto"></main></body></html>'
        )

        async with async_playwright() as driver:
            browser = await self._launch_browser(driver)
            try:
                ctx, page = await self._setup_isolated_page(
                    browser,
                    color_scheme="light",
                    html_body=shell_html,
                    console_errors=console_errors,
                    page_errors=page_errors,
                )
                try:
                    await page.add_style_tag(
                        content=assets.get(".css", "") + "body{overflow:visible}"
                    )
                    await page.evaluate(assets.get(".js", ""))
                    await page.evaluate("(data)=>window.renderBook(data)", [chapter_package])
                    await page.wait_for_function(
                        "()=>document.querySelectorAll('.chapter-document,.chapter-error').length>=1"
                    )
                    await _collect_chapter_error(page, page_errors)
                    launch_buttons = page.locator("button", has_text="启动交互")
                    btn_count = min(await launch_buttons.count(), 10)
                    for _ in range(btn_count):
                        try:
                            target_btn = getattr(launch_buttons, "first", launch_buttons)
                            if await target_btn.is_visible() and await target_btn.is_enabled():
                                await target_btn.click(timeout=1500)
                        except Exception:
                            break
                    if btn_count > 0:
                        await page.wait_for_timeout(100)
                    await page.evaluate("document.fonts.ready")
                    await page.screenshot(path=light_png, full_page=True, animations="disabled")

                    await page.emulate_media(color_scheme="dark")
                    await page.evaluate(
                        "() => document.documentElement.setAttribute('data-theme', 'dark')"
                    )
                    if btn_count > 0:
                        await page.wait_for_timeout(50)
                    await page.screenshot(path=dark_png, full_page=True, animations="disabled")
                finally:
                    await ctx.close()
            finally:
                await browser.close()

        return RenderResult(
            light_png=light_png,
            dark_png=dark_png,
            console_errors=console_errors,
            page_errors=page_errors,
            interaction_events=[],
        )
