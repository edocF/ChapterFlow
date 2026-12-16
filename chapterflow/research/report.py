"""Synthesize a single Markdown report from checked excerpts, without worker transcripts."""

import json
import re

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from chapterflow.prompts import load_prompt
from chapterflow.providers.base import LLMProvider
from chapterflow.research.models import EvidencePack
from chapterflow.research.researcher import _with_prompt_metadata

CITATION = re.compile(r"\[(F[1-9]\d*)\]")
HEADING = re.compile(r"^## (.+)$", re.MULTILINE)


def report_sections(text: str) -> list[tuple[str, int, str]]:
    """Use the same line numbers as read_file, including Unicode line boundaries."""
    headings = list(HEADING.finditer(text))
    sections = []
    for i, match in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
        line = len(text[:match.start()].splitlines()) + 1
        sections.append((match[1].strip(), line, text[match.end():end].strip()))
    return sections


def validate_report(text: str, pack: EvidencePack) -> str:
    text = text.strip().replace("\r\n", "\n")
    sections = report_sections(text)
    if (not text.startswith("## Summary\n") or not 3 <= len(sections) <= 9
            or sections[-1][0] != "Limitations" or len(sections[0][2]) > 2000):
        raise ValueError("Missing or oversized report sections")
    if any(not title or len(title) > 120 or not body for title, _, body in sections):
        raise ValueError("Empty section or oversized heading")
    if any(not CITATION.search(body) for _, _, body in sections[:-1]):
        raise ValueError("Missing finding citations")
    # Only the application renders links from verified sources.
    if re.search(r"https?://|\[[^\]\n]*\]|\]\(", CITATION.sub("", text), re.I):
        raise ValueError("Unexpected URL or reference")
    sources = {s.id: s.url for s in pack.source_docs}
    references = []
    for ref in dict.fromkeys(CITATION.findall(text)):
        number = int(ref[1:])
        if number > len(pack.findings):
            raise ValueError("Unknown finding")
        finding = pack.findings[number - 1]
        if sources.get(finding.source_id) != finding.source_url:
            raise ValueError("Unresolved source")
        references.append(f"- [{ref}] {finding.id} ({finding.source_id}) {finding.source_url}")
    return text + "\n\n## References\n\n" + "\n".join(references) + "\n"


async def write_report(provider: LLMProvider, model: str, pack: EvidencePack, notes: list[str],
                       config: RunnableConfig) -> str:
    prompt = load_prompt("research-report")
    payload = {
        "topic": pack.topic, "brief": pack.research_brief, "date": pack.research_on,
        "worker_notes": notes,
        "findings": {f"F{i}": f.model_dump(exclude={"id", "source_url"})
                     for i, f in enumerate(pack.findings, 1)},
        "sources": [s.model_dump() for s in pack.source_docs],
        "gaps": pack.gaps,
        # Discarded excerpts may contain fabricated claims. Keep them out of synthesis.
        "warnings": [w for w in pack.warnings if not w.startswith("已舍弃来源")],
    }
    response = await provider.chat(
        messages=[SystemMessage(content=prompt.compile()),
                  HumanMessage(content=json.dumps(payload, ensure_ascii=False, separators=(",", ":")))],
        model=model, max_tokens=8192, temperature=0.2,
        config=_with_prompt_metadata(config, prompt),
    )
    if (response.response_metadata.get("finish_reason") in {"length", "error", "content_filter"}
            or not isinstance(response.content, str) or response.tool_calls):
        raise ValueError("Incomplete research report")
    return validate_report(response.content, pack)
