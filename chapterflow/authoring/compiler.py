"""Deterministic chapter assembly and compilation to chapter-package-v1."""

from __future__ import annotations

import html
import re
from typing import Any

from pydantic import AnyUrl, TypeAdapter, ValidationError

from chapterflow.authoring.models import (
    BlueprintChapter,
    BookBlueprint,
    ChapterScript,
    InteractiveArtifact,
    InteractiveSpec,
    ResearchBrief,
    SectionDraft,
)

_URL_ADAPTER = TypeAdapter(AnyUrl)
_INTERACTION_PLACEHOLDER_RE = re.compile(r"\{\{\s*interaction:([a-zA-Z0-9_.-]+)\s*\}\}")


def _is_valid_uri(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        _URL_ADAPTER.validate_python(value.strip())
        return True
    except ValidationError:
        return False


def _find_blueprint_chapter(
    blueprint: BookBlueprint | None,
    chapter_key: str | None,
) -> tuple[BlueprintChapter | None, BlueprintChapter | None]:
    if blueprint is None or not chapter_key:
        return None, None
    for idx, chapter in enumerate(blueprint.chapters):
        if chapter.chapter_key == chapter_key:
            next_ch = blueprint.chapters[idx + 1] if idx + 1 < len(blueprint.chapters) else None
            return chapter, next_ch
    return None, None


def _format_comparison_table(block: dict[str, Any]) -> str:
    if isinstance(block.get("content"), str) and block["content"].strip():
        return block["content"].strip()
    if isinstance(block.get("markdown"), str) and block["markdown"].strip():
        return block["markdown"].strip()

    headers = block.get("headers") or block.get("columns") or []
    rows = block.get("rows") or []
    if not isinstance(headers, list) or not headers:
        if isinstance(rows, list) and rows:
            return "\n".join(str(r) for r in rows)
        return str(block.get("title") or "Comparison Table")

    header_cells = [str(h) for h in headers]
    lines = [
        "| " + " | ".join(header_cells) + " |",
        "| " + " | ".join("---" for _ in header_cells) + " |",
    ]
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, list):
                padded = [str(row[i]) if i < len(row) else "" for i in range(len(header_cells))]
                lines.append("| " + " | ".join(padded) + " |")
            elif isinstance(row, dict):
                padded = [str(row.get(col, "")) for col in header_cells]
                lines.append("| " + " | ".join(padded) + " |")
    return "\n".join(lines)


def _render_scenario_html(title: str, scenario_dsl: dict[str, Any]) -> str:
    steps = scenario_dsl.get("steps")
    summary = str(scenario_dsl.get("summary") or "").strip()
    parts = [
        '<div style="font-family:system-ui,sans-serif;padding:12px;">',
        f"<h3>{html.escape(title)}</h3>",
    ]
    if isinstance(steps, list):
        for idx, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                continue
            prompt = html.escape(str(step.get("prompt") or f"Step {idx}"))
            parts.append(f"<div><p><strong>{idx}. {prompt}</strong></p><ul>")
            options = step.get("options")
            if isinstance(options, list):
                for opt in options:
                    if isinstance(opt, dict):
                        label = html.escape(str(opt.get("label") or opt.get("id") or "Option"))
                        feedback = str(opt.get("feedback") or "").strip()
                        if feedback:
                            parts.append(f"<li>{label} — {html.escape(feedback)}</li>")
                        else:
                            parts.append(f"<li>{label}</li>")
            parts.append("</ul></div>")
    if summary:
        parts.append(f"<p><em>{html.escape(summary)}</em></p>")
    parts.append("</div>")
    return "".join(parts)


def _alloc_interaction_id(preferred: str, used: set[str]) -> str:
    base = preferred.strip() or "interaction"
    candidate = base
    suffix = 1
    while candidate in used:
        suffix += 1
        candidate = f"{base}_{suffix}"
    used.add(candidate)
    return candidate


def _extract_telemetry_fields(block: dict[str, Any]) -> list[str]:
    raw = block.get("telemetry_fields")
    if not isinstance(raw, list):
        schema = block.get("telemetry_schema")
        raw = schema.get("fields") if isinstance(schema, dict) else None
    if not isinstance(raw, list):
        return []
    return [str(item).strip() for item in raw if str(item).strip()]


def _normalize_scenario_steps(scenario_dsl: dict[str, Any]) -> list[dict[str, Any]]:
    raw_steps = scenario_dsl.get("steps")
    if not isinstance(raw_steps, list):
        return []
    steps: list[dict[str, Any]] = []
    for s_idx, raw_step in enumerate(raw_steps, start=1):
        if not isinstance(raw_step, dict):
            continue
        step_id = str(raw_step.get("id") or f"step_{s_idx}").strip() or f"step_{s_idx}"
        prompt = str(raw_step.get("prompt") or f"Step {s_idx}").strip() or f"Step {s_idx}"
        raw_options = raw_step.get("options")
        if not isinstance(raw_options, list):
            continue
        options: list[dict[str, Any]] = []
        for o_idx, raw_opt in enumerate(raw_options, start=1):
            if not isinstance(raw_opt, dict):
                continue
            opt_id = str(raw_opt.get("id") or f"opt_{o_idx}").strip() or f"opt_{o_idx}"
            label = str(raw_opt.get("label") or opt_id).strip() or opt_id
            feedback = str(raw_opt.get("feedback") or "").strip()
            opt_entry: dict[str, Any] = {
                "id": opt_id,
                "label": label,
                "feedback": feedback,
            }
            next_state = raw_opt.get("next_state")
            if isinstance(next_state, str) and next_state.strip():
                opt_entry["next_state"] = next_state.strip()
            options.append(opt_entry)
        if options:
            steps.append({"id": step_id, "prompt": prompt, "options": options})
    return steps


def _convert_v2_block(
    block: dict[str, Any],
    *,
    used_interaction_ids: set[str] | None = None,
) -> dict[str, Any] | None:
    block_type = str(block.get("type") or "").strip()

    if block_type == "RichText":
        content = str(
            block.get("content") or block.get("markdown") or block.get("text") or ""
        ).strip()
        if not content:
            return None
        return {"type": "RichText", "props": {"content": content}, "children": []}

    if block_type == "CodeBlock":
        code = str(block.get("code") if block.get("code") is not None else "")
        props: dict[str, Any] = {"code": code}
        if isinstance(block.get("language"), str) and block["language"].strip():
            props["language"] = block["language"].strip()
        if isinstance(block.get("title"), str) and block["title"].strip():
            props["title"] = block["title"].strip()
        return {"type": "CodeBlock", "props": props, "children": []}

    if block_type == "ComparisonTable":
        table_md = _format_comparison_table(block).strip() or "Comparison"
        return {"type": "RichText", "props": {"content": table_md}, "children": []}

    if block_type in {"PitfallBox", "CollapsibleNote", "Callout"}:
        body = str(
            block.get("body") or block.get("content") or block.get("markdown") or ""
        ).strip()
        if not body:
            return None
        default_tone = "warning" if block_type == "PitfallBox" else "note"
        raw_tone = str(block.get("tone") or default_tone)
        tone = raw_tone if raw_tone in {"note", "tip", "warning", "misconception"} else default_tone
        props = {"tone": tone, "body": body}
        if isinstance(block.get("title"), str) and block["title"].strip():
            props["title"] = block["title"].strip()
        return {"type": "Callout", "props": props, "children": []}

    if block_type in {"ImageBlock", "Image"}:
        url = str(block.get("url") or block.get("src") or "").strip()
        alt = str(block.get("alt") or block.get("caption") or block.get("title") or "").strip()
        if _is_valid_uri(url) and alt:
            props = {"src": url, "alt": alt}
            if isinstance(block.get("caption"), str) and block["caption"].strip():
                props["caption"] = block["caption"].strip()
            if isinstance(block.get("attribution"), str) and block["attribution"].strip():
                props["attribution"] = block["attribution"].strip()
            aspect = block.get("aspect")
            if aspect in {"wide", "standard", "square", "portrait"}:
                props["aspect"] = aspect
            return {"type": "Image", "props": props, "children": []}
        fallback_body = alt or url or "Image placeholder"
        return {
            "type": "Callout",
            "props": {"tone": "note", "body": fallback_body},
            "children": [],
        }

    if block_type in {
        "InteractiveDiagram",
        "InteractiveSimulator",
        "InteractiveScenario",
        "InteractiveAnimation",
        "InteractiveDemo",
        "RemotionAnimation",
    }:
        raw_title = str(
            block.get("title") or block.get("component_id") or "Interactive Component"
        ).strip()
        title = (raw_title or "Interactive Component")[:120]
        if block.get("verification_passed") is False:
            return {
                "type": "Callout",
                "props": {
                    "tone": "warning",
                    "title": f"Interactive Fallback: {title}",
                    "body": "Interactive component could not be verified and was rendered as static guidance.",
                },
                "children": [],
            }

        is_diagram = block_type == "InteractiveDiagram" or block.get("kind") == "diagram"
        if is_diagram:
            image_urls = block.get("image_urls")
            first_url = (
                str(image_urls[0]).strip()
                if isinstance(image_urls, list) and image_urls and isinstance(image_urls[0], str)
                else ""
            )
            if _is_valid_uri(first_url):
                img_props: dict[str, Any] = {
                    "src": first_url,
                    "alt": title,
                    "aspect": "wide",
                }
                desc = str(block.get("description") or "").strip()
                if desc:
                    img_props["caption"] = desc[:600]
                return {"type": "Image", "props": img_props, "children": []}

        has_html_animation = (
            block.get("kind") == "animation"
            and isinstance(block.get("html"), str)
            and bool(block["html"].strip())
        )
        is_animation = (not has_html_animation) and (
            block_type in {"InteractiveAnimation", "RemotionAnimation"}
            or (block.get("kind") == "animation" and isinstance(block.get("animation_spec"), dict))
        )
        if is_animation:
            anim_spec = (
                block["animation_spec"]
                if isinstance(block.get("animation_spec"), dict)
                else block
            )
            scenes = _normalize_remotion_scenes(anim_spec.get("scenes"))
            if scenes:
                raw_iid = str(
                    block.get("interaction_id") or block.get("component_id") or title or "animation"
                ).strip()
                iid = (
                    _alloc_interaction_id(raw_iid, used_interaction_ids)
                    if used_interaction_ids is not None
                    else (raw_iid or "animation")
                )
                anim_props: dict[str, Any] = {
                    "interaction_id": iid,
                    "title": title,
                    "scenes": scenes,
                }
                desc = str(block.get("description") or anim_spec.get("description") or "").strip()
                if desc:
                    anim_props["description"] = desc[:600]
                raw_fps = anim_spec.get("fps")
                if isinstance(raw_fps, int) and 15 <= raw_fps <= 60:
                    anim_props["fps"] = raw_fps
                raw_w = anim_spec.get("width")
                if isinstance(raw_w, int) and 320 <= raw_w <= 1920:
                    anim_props["width"] = raw_w
                raw_h = anim_spec.get("height")
                if isinstance(raw_h, int) and 200 <= raw_h <= 1080:
                    anim_props["height"] = raw_h
                raw_style = anim_spec.get("style")
                if raw_style in {"minimal", "data", "narrative", "terminal"}:
                    anim_props["style"] = raw_style
                fields = _extract_telemetry_fields(block)
                if fields:
                    anim_props["telemetry_fields"] = fields
                return {"type": "RemotionAnimation", "props": anim_props, "children": []}

        is_scenario = block_type == "InteractiveScenario" or (
            block.get("kind") == "scenario" and isinstance(block.get("scenario_dsl"), dict)
        )
        if is_scenario and isinstance(block.get("scenario_dsl"), dict):
            steps = _normalize_scenario_steps(block["scenario_dsl"])
            if steps:
                raw_iid = str(
                    block.get("interaction_id") or block.get("component_id") or title or "scenario"
                ).strip()
                iid = (
                    _alloc_interaction_id(raw_iid, used_interaction_ids)
                    if used_interaction_ids is not None
                    else (raw_iid or "scenario")
                )
                scenario_props: dict[str, Any] = {
                    "interaction_id": iid,
                    "title": title,
                    "steps": steps,
                }
                summary = str(block["scenario_dsl"].get("summary") or "").strip()
                if summary:
                    scenario_props["summary"] = summary
                fields = _extract_telemetry_fields(block)
                if fields:
                    scenario_props["telemetry_fields"] = fields
                return {"type": "ScenarioSandbox", "props": scenario_props, "children": []}

        raw_html = block.get("html")
        if isinstance(raw_html, str) and raw_html.strip():
            html_str = raw_html.strip()[:32000]
        elif isinstance(block.get("scenario_dsl"), dict):
            html_str = _render_scenario_html(title, block["scenario_dsl"])[:32000]
        else:
            return {
                "type": "Callout",
                "props": {
                    "tone": "note",
                    "title": title,
                    "body": str(block.get("description") or title),
                },
                "children": [],
            }

        props = {"title": title, "html": html_str}
        if isinstance(block.get("css"), str) and block["css"].strip():
            props["css"] = block["css"][:16000]
        if isinstance(block.get("javascript"), str) and block["javascript"].strip():
            props["javascript"] = block["javascript"][:32000]
        if isinstance(block.get("description"), str) and block["description"].strip():
            props["description"] = block["description"].strip()[:600]
        raw_iid = str(block.get("interaction_id") or block.get("component_id") or "").strip()
        if raw_iid:
            props["interaction_id"] = (
                _alloc_interaction_id(raw_iid, used_interaction_ids)
                if used_interaction_ids is not None
                else raw_iid
            )
        fields = _extract_telemetry_fields(block)
        if fields:
            props["telemetry_fields"] = fields
        return {"type": "InteractiveDemo", "props": props, "children": []}

    fallback_text = str(
        block.get("content") or block.get("body") or block.get("markdown") or block.get("title") or ""
    ).strip()
    if not fallback_text:
        return None
    return {"type": "RichText", "props": {"content": fallback_text}, "children": []}


def _normalize_choice_options(raw_options: Any) -> list[dict[str, str]]:
    if not isinstance(raw_options, list):
        return []
    normalized: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_options):
        if isinstance(item, dict):
            raw_id = str(item.get("id") or f"opt_{idx + 1}").strip() or f"opt_{idx + 1}"
            label = str(item.get("label") or item.get("text") or raw_id).strip()
        else:
            label = str(item).strip()
            raw_id = f"opt_{idx + 1}"
        if not label:
            continue
        opt_id = raw_id
        suffix = 1
        while opt_id in seen_ids:
            suffix += 1
            opt_id = f"{raw_id}_{suffix}"
        seen_ids.add(opt_id)
        normalized.append({"id": opt_id, "label": label})
    return normalized


def _resolve_correct_option_ids(
    question: dict[str, Any],
    options: list[dict[str, str]],
) -> list[str]:
    option_ids = [opt["id"] for opt in options]
    option_id_set = set(option_ids)

    raw_correct = question.get("correct_option_ids")
    if isinstance(raw_correct, list):
        matched = [str(x) for x in raw_correct if str(x) in option_id_set]
        if matched:
            return list(dict.fromkeys(matched))

    answer = question.get("answer")
    if isinstance(answer, str) and answer.strip():
        ans = answer.strip()
        if ans in option_id_set:
            return [ans]
        for opt in options:
            if opt["label"] == ans:
                return [opt["id"]]

    correct_index = question.get("correct_index")
    if isinstance(correct_index, int) and 0 <= correct_index < len(options):
        return [options[correct_index]["id"]]

    return [options[0]["id"]]


def _resolve_question_explanation(question: dict[str, Any]) -> str:
    explanation = str(question.get("explanation") or "").strip()
    if explanation:
        return explanation
    diag = question.get("diagnostic_explanations")
    if isinstance(diag, dict) and diag:
        parts = [f"{k}: {v}" for k, v in diag.items() if str(v).strip()]
        if parts:
            return " ".join(parts)
    return "Review the section explanation and running example."


def _normalize_remotion_scenes(raw_scenes: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_scenes, list):
        return []
    allowed_kinds = {"heading", "text", "badge", "code", "box", "arrow", "metric", "list"}
    allowed_motions = {"fade", "slide_up", "scale_spring", "typewriter", "highlight"}
    allowed_tones = {"default", "accent", "success", "warning", "danger", "muted"}
    allowed_transitions = {"cut", "fade", "slide"}
    scenes: list[dict[str, Any]] = []
    for s_idx, raw_scene in enumerate(raw_scenes[:12], start=1):
        if not isinstance(raw_scene, dict):
            continue
        scene_id = str(raw_scene.get("id") or f"scene_{s_idx}").strip() or f"scene_{s_idx}"
        scene_title = str(raw_scene.get("title") or f"Scene {s_idx}").strip() or f"Scene {s_idx}"
        raw_elements = raw_scene.get("elements")
        if not isinstance(raw_elements, list):
            continue
        elements: list[dict[str, Any]] = []
        for e_idx, raw_el in enumerate(raw_elements[:12], start=1):
            if not isinstance(raw_el, dict):
                continue
            content = str(raw_el.get("content") or "").strip()
            if not content:
                continue
            el_id = str(raw_el.get("id") or f"el_{e_idx}").strip() or f"el_{e_idx}"
            raw_kind = str(raw_el.get("kind") or "text").strip()
            kind = raw_kind if raw_kind in allowed_kinds else "text"
            el_entry: dict[str, Any] = {"id": el_id, "kind": kind, "content": content}
            subtext = raw_el.get("subtext")
            if isinstance(subtext, str) and subtext.strip():
                el_entry["subtext"] = subtext.strip()
            for coord in ("x", "y"):
                val = raw_el.get(coord)
                if isinstance(val, (int, float)) and not isinstance(val, bool) and 0 <= val <= 100:
                    el_entry[coord] = float(val)
            enter = raw_el.get("enter_frame")
            if isinstance(enter, int) and not isinstance(enter, bool) and enter >= 0:
                el_entry["enter_frame"] = enter
            motion = raw_el.get("motion")
            if motion in allowed_motions:
                el_entry["motion"] = motion
            tone = raw_el.get("tone")
            if tone in allowed_tones:
                el_entry["tone"] = tone
            elements.append(el_entry)
        if not elements:
            continue
        scene_entry: dict[str, Any] = {
            "id": scene_id,
            "title": scene_title,
            "elements": elements,
        }
        duration = raw_scene.get("duration_frames")
        if isinstance(duration, int) and not isinstance(duration, bool) and 15 <= duration <= 600:
            scene_entry["duration_frames"] = duration
        caption = raw_scene.get("caption")
        if isinstance(caption, str) and caption.strip():
            scene_entry["caption"] = caption.strip()
        transition = raw_scene.get("transition")
        if transition in allowed_transitions:
            scene_entry["transition"] = transition
        scenes.append(scene_entry)
    return scenes


def _build_interactive_block(
    component_id: str,
    *,
    spec: InteractiveSpec | None,
    artifact: InteractiveArtifact | None,
) -> dict[str, Any]:
    kind = (
        artifact.kind
        if artifact is not None
        else (spec.kind if spec is not None else "simulator")
    )
    if kind == "diagram":
        block_type = "InteractiveDiagram"
    elif kind == "simulator":
        block_type = "InteractiveSimulator"
    elif kind == "animation":
        block_type = "InteractiveAnimation"
    else:
        block_type = "InteractiveScenario"
    block: dict[str, Any] = {
        "type": block_type,
        "component_id": component_id,
        "kind": kind,
        "title": spec.title if spec is not None and spec.title.strip() else component_id,
    }
    if spec is not None:
        block["placement"] = spec.placement
        if spec.expected_insight.strip():
            block["description"] = spec.expected_insight.strip()
    if artifact is not None:
        if artifact.kind == "diagram":
            block["diagram_json"] = artifact.diagram_json
            if artifact.html is not None:
                block["html"] = artifact.html
        elif artifact.kind == "simulator":
            block["html"] = artifact.html
            if artifact.scenario_dsl is not None:
                block["scenario_dsl"] = artifact.scenario_dsl
        elif artifact.kind == "animation":
            if artifact.html is not None:
                block["html"] = artifact.html
            if artifact.animation_spec is not None:
                block["animation_spec"] = artifact.animation_spec
        else:
            block["scenario_dsl"] = artifact.scenario_dsl
            if artifact.html is not None:
                block["html"] = artifact.html
        block["telemetry_schema"] = dict(artifact.telemetry_schema)
        block["verification_passed"] = artifact.verification_passed
        block["issues"] = list(artifact.issues)
        block["image_urls"] = list(artifact.image_urls)
    return block


def assemble_candidate_chapter(
    chapter_script: ChapterScript,
    section_drafts: dict[str, SectionDraft],
    interactive_artifacts: dict[str, InteractiveArtifact],
    *,
    assessment: dict[str, Any] | None = None,
    research_brief: ResearchBrief | None = None,
) -> dict[str, Any]:
    """Deterministically assemble Stage 3A/3B outputs into a chapter-package-v2 dict."""
    spec_by_id = {spec.component_id: spec for spec in chapter_script.interactions}
    sections: list[dict[str, Any]] = []
    sections_by_id: dict[str, dict[str, Any]] = {}
    referenced_ids: set[str] = set()
    takeaways: list[str] = []

    for section_spec in chapter_script.sections:
        draft = section_drafts.get(section_spec.section_id)
        markdown = draft.markdown if draft is not None else ""
        blocks: list[dict[str, Any]] = []

        cursor = 0
        for match in _INTERACTION_PLACEHOLDER_RE.finditer(markdown):
            chunk = markdown[cursor : match.start()].strip()
            if chunk:
                blocks.append({"type": "RichText", "content": chunk})
            cid = match.group(1).strip()
            if cid:
                blocks.append(
                    _build_interactive_block(
                        cid,
                        spec=spec_by_id.get(cid),
                        artifact=interactive_artifacts.get(cid),
                    )
                )
                referenced_ids.add(cid)
            cursor = match.end()

        tail = markdown[cursor:].strip()
        if tail:
            blocks.append({"type": "RichText", "content": tail})

        sec_title = (
            draft.title.strip()
            if draft is not None and draft.title.strip()
            else section_spec.title
        )
        sec_doc: dict[str, Any] = {
            "section_id": section_spec.section_id,
            "title": sec_title,
            "lead_question": section_spec.conflict,
            "mental_model": section_spec.target_leap,
            "blocks": blocks,
        }
        sections.append(sec_doc)
        sections_by_id[section_spec.section_id] = sec_doc

        for anchor in section_spec.key_takeaway_anchors:
            cleaned = anchor.strip()
            if cleaned and cleaned not in takeaways:
                takeaways.append(cleaned)

    if not takeaways:
        takeaways = [
            s.target_leap.strip()
            for s in chapter_script.sections
            if s.target_leap.strip()
        ]

    for spec in chapter_script.interactions:
        if spec.component_id in referenced_ids:
            continue
        target_sec = sections_by_id.get(spec.section_id) or sections[-1]
        injected = _build_interactive_block(
            spec.component_id,
            spec=spec,
            artifact=interactive_artifacts.get(spec.component_id),
        )
        if spec.placement == "before_explain":
            target_sec["blocks"].insert(0, injected)
        else:
            target_sec["blocks"].append(injected)
        referenced_ids.add(spec.component_id)

    candidate: dict[str, Any] = {
        "schema_version": "chapter-package-v2",
        "chapter_key": chapter_script.chapter_key,
        "title": chapter_script.title,
        "sections": sections,
        "takeaway_checklist": takeaways,
    }
    if assessment is not None:
        candidate["assessment"] = assessment

    if research_brief is not None:
        sources: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for finding in research_brief.findings:
            url = finding.url.strip()
            title = finding.claim.strip() or url
            if _is_valid_uri(url) and url not in seen_urls:
                seen_urls.add(url)
                sources.append({"title": title, "url": url})
        if sources:
            candidate["sources"] = sources

    return candidate


def compile_candidate_package(
    candidate_chapter: dict[str, Any],
    *,
    chapter_script: ChapterScript | None = None,
    blueprint: BookBlueprint | None = None,
) -> dict[str, Any]:
    """Compile a chapter-package-v2 dict into a valid chapter-package-v1 dict."""
    chapter_key = str(
        candidate_chapter.get("chapter_key")
        or (chapter_script.chapter_key if chapter_script is not None else "")
        or ""
    ).strip()
    bp_chapter, next_bp_chapter = _find_blueprint_chapter(blueprint, chapter_key)

    title = str(
        candidate_chapter.get("title")
        or (chapter_script.title if chapter_script is not None else "")
        or (bp_chapter.title if bp_chapter is not None else "")
        or "Untitled Chapter"
    ).strip()

    learning_goal = str(
        candidate_chapter.get("learning_goal")
        or (bp_chapter.intent if bp_chapter is not None else "")
        or (blueprint.goal if blueprint is not None else "")
        or title
    ).strip()

    raw_sections = candidate_chapter.get("sections")
    section_list = raw_sections if isinstance(raw_sections, list) else []

    raw_minutes = candidate_chapter.get("estimated_minutes")
    if isinstance(raw_minutes, int) and not isinstance(raw_minutes, bool):
        estimated_minutes = max(1, min(90, raw_minutes))
    else:
        estimated_minutes = max(5, min(90, max(1, len(section_list)) * 5))

    elements: dict[str, dict[str, Any]] = {}
    root_children: list[str] = []
    used_interaction_ids: set[str] = set()

    def _unique_id(preferred: str) -> str:
        base = preferred or "el"
        candidate_id = base
        counter = 1
        while candidate_id in elements:
            counter += 1
            candidate_id = f"{base}_{counter}"
        return candidate_id

    for sec_idx, raw_sec in enumerate(section_list, start=1):
        if not isinstance(raw_sec, dict):
            continue
        sec_title = str(raw_sec.get("title") or f"Section {sec_idx}").strip() or f"Section {sec_idx}"
        sec_props: dict[str, Any] = {"title": sec_title}
        if isinstance(raw_sec.get("lead_question"), str) and raw_sec["lead_question"].strip():
            sec_props["purpose"] = raw_sec["lead_question"].strip()

        sec_children: list[str] = []
        if isinstance(raw_sec.get("mental_model"), str) and raw_sec["mental_model"].strip():
            mm_id = _unique_id(f"el_{sec_idx}_mental_model")
            elements[mm_id] = {
                "type": "Callout",
                "props": {
                    "tone": "tip",
                    "title": "Mental Model",
                    "body": raw_sec["mental_model"].strip(),
                },
                "children": [],
            }
            sec_children.append(mm_id)

        raw_blocks = raw_sec.get("blocks")
        if isinstance(raw_blocks, list):
            for blk_idx, raw_blk in enumerate(raw_blocks, start=1):
                if not isinstance(raw_blk, dict):
                    continue
                converted = _convert_v2_block(
                    raw_blk, used_interaction_ids=used_interaction_ids
                )
                if converted is None:
                    continue
                blk_id = _unique_id(f"el_{sec_idx}_{blk_idx}")
                elements[blk_id] = converted
                sec_children.append(blk_id)

        sec_el_id = _unique_id(f"sec_{sec_idx}")
        elements[sec_el_id] = {
            "type": "Section",
            "props": sec_props,
            "children": sec_children,
        }
        root_children.append(sec_el_id)

    checklist = candidate_chapter.get("takeaway_checklist")
    checklist_items = (
        [str(item).strip() for item in checklist if str(item).strip()]
        if isinstance(checklist, list)
        else []
    )
    if checklist_items:
        checklist_el_id = _unique_id("el_takeaways")
        elements[checklist_el_id] = {
            "type": "Callout",
            "props": {
                "tone": "tip",
                "title": "Key Takeaways",
                "body": "\n".join(f"- {item}" for item in checklist_items),
            },
            "children": [],
        }
        sec_takeaway_id = _unique_id("sec_takeaways")
        elements[sec_takeaway_id] = {
            "type": "Section",
            "props": {"title": "Key Takeaways"},
            "children": [checklist_el_id],
        }
        root_children.append(sec_takeaway_id)

    assessment_map: dict[str, dict[str, Any]] = {}
    raw_assessment = candidate_chapter.get("assessment")
    if isinstance(raw_assessment, dict) and isinstance(raw_assessment.get("questions"), list):
        assess_children: list[str] = []
        for q_idx, raw_q in enumerate(raw_assessment["questions"], start=1):
            if not isinstance(raw_q, dict):
                continue
            prompt = str(raw_q.get("prompt") or raw_q.get("question") or "").strip()
            if not prompt:
                continue

            base_qid = str(raw_q.get("id") or f"q_{q_idx}").strip() or f"q_{q_idx}"
            interaction_id = _alloc_interaction_id(base_qid, used_interaction_ids)

            options = _normalize_choice_options(raw_q.get("options") or raw_q.get("choices"))
            if len(options) >= 2:
                correct_ids = _resolve_correct_option_ids(raw_q, options)
                selection = (
                    "multiple"
                    if len(correct_ids) > 1 or raw_q.get("selection") == "multiple"
                    else "single"
                )
                q_el_id = _unique_id(f"el_question_{q_idx}")
                elements[q_el_id] = {
                    "type": "ChoiceQuestion",
                    "props": {
                        "interaction_id": interaction_id,
                        "prompt": prompt,
                        "selection": selection,
                        "options": options,
                    },
                    "children": [],
                }
                assess_children.append(q_el_id)
                assessment_map[interaction_id] = {
                    "kind": "choice",
                    "correct_option_ids": correct_ids,
                    "explanation": _resolve_question_explanation(raw_q),
                }
            else:
                q_el_id = _unique_id(f"el_short_answer_{q_idx}")
                elements[q_el_id] = {
                    "type": "ShortAnswer",
                    "props": {
                        "interaction_id": interaction_id,
                        "prompt": prompt,
                    },
                    "children": [],
                }
                assess_children.append(q_el_id)

        if assess_children:
            sec_assess_id = _unique_id("sec_assessment")
            elements[sec_assess_id] = {
                "type": "Section",
                "props": {"title": "Practice & Synthesis"},
                "children": assess_children,
            }
            root_children.append(sec_assess_id)

    elements["root"] = {
        "type": "ChapterRoot",
        "props": {},
        "children": root_children,
    }

    sources: list[dict[str, Any]] = []
    raw_sources = candidate_chapter.get("sources")
    if isinstance(raw_sources, list):
        for item in raw_sources:
            if not isinstance(item, dict):
                continue
            src_title = str(item.get("title") or "").strip()
            src_url = str(item.get("url") or "").strip()
            if src_title and _is_valid_uri(src_url):
                entry: dict[str, Any] = {"title": src_title, "url": src_url}
                if isinstance(item.get("source_id"), str) and item["source_id"].strip():
                    entry["source_id"] = item["source_id"].strip()
                sources.append(entry)

    raw_handoff = candidate_chapter.get("handoff")
    if (
        isinstance(raw_handoff, dict)
        and isinstance(raw_handoff.get("summary"), str)
        and raw_handoff["summary"].strip()
        and isinstance(raw_handoff.get("next_focus"), str)
        and raw_handoff["next_focus"].strip()
    ):
        handoff = {
            "summary": raw_handoff["summary"].strip(),
            "next_focus": raw_handoff["next_focus"].strip(),
        }
    else:
        summary = (
            "; ".join(checklist_items)
            if checklist_items
            else f"Completed chapter '{title}'."
        )
        next_focus = (
            f"{next_bp_chapter.title}: {next_bp_chapter.intent}".strip(": ")
            if next_bp_chapter is not None
            else "Review key takeaways and apply them in practice."
        )
        handoff = {"summary": summary, "next_focus": next_focus}

    compiled: dict[str, Any] = {
        "schema_version": "chapter-package-v1",
        "title": title,
        "learning_goal": learning_goal,
        "estimated_minutes": estimated_minutes,
        "render_spec": {
            "root": "root",
            "elements": elements,
        },
        "assessment": assessment_map,
        "sources": sources,
        "handoff": handoff,
    }
    raw_warnings = candidate_chapter.get("warnings")
    if isinstance(raw_warnings, list):
        warnings = [str(w).strip() for w in raw_warnings if str(w).strip()]
        if warnings:
            compiled["warnings"] = warnings
    return compiled
