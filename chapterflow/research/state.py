import operator
from typing import Annotated, NotRequired, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph import add_messages

from chapterflow.research.models import EvidencePack, Finding


def merge_page_content(existing: str, new: str) -> str:
    """合并同一 URL 的多次抓取/分页片段，避免后续分段覆盖前文。"""
    if not existing:
        return new
    if not new or new in existing:
        return existing
    if existing in new:
        return new
    return f"{existing}\n\n---\n\n{new}"


def merge_page_stores(dict1: dict[str, str], dict2: dict[str, str]) -> dict[str, str]:
    """合并两个 page_store，同一 URL 的不同分页/片段增量拼接保留。"""
    merged = dict(dict1)
    for url, text in dict2.items():
        merged[url] = merge_page_content(merged.get(url, ""), text)
    return merged


def merge_dicts(dict1: dict[str, str], dict2: dict[str, str]) -> dict[str, str]:
    """Merges two dictionaries into one, with dict2 overwriting overlapping keys."""
    return {**dict1, **dict2}


class ResearcherState(TypedDict):
    """
    A TypedDict representing the state of a research process.

    Attributes:
        current_step (str): The current step in the research process.
        completed_steps (list[str]): A list of steps that have been completed.
        pending_steps (list[str]): A list of steps that are pending.
        results (dict[str, str]): A dictionary containing the results of the research.
    """
    research_topic: str
    research_messages: Annotated[list[BaseMessage], add_messages]
    tool_call_interactions: int
    page_store: Annotated[dict[str, str], merge_page_stores]
    page_titles: Annotated[dict[str, str], merge_dicts]
    queries_used: Annotated[list[str], operator.add]
    warnings: Annotated[list[str], operator.add]
    compressed_research: str
    findings: list[Finding]
    gaps: list[str]
    deadline: NotRequired[float | None]


class SupervisorState(TypedDict):
    """外层研究主管的状态：只保存研究简报、压缩笔记与汇总证据，与子研究员原始对话严格隔离。"""

    topic: str
    research_brief: str
    supervisor_messages: Annotated[list[BaseMessage], add_messages]
    research_iterations: int
    notes: Annotated[list[str], operator.add]
    raw_findings: Annotated[list[Finding], operator.add]
    page_store: Annotated[dict[str, str], merge_page_stores]
    page_titles: Annotated[dict[str, str], merge_dicts]
    queries_used: Annotated[list[str], operator.add]
    gaps: Annotated[list[str], operator.add]
    warnings: Annotated[list[str], operator.add]
    evidence_pack: EvidencePack | None
    report: NotRequired[str]
