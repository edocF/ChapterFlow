"""从已有工具（web_search / web_fetch）的返回字符串中提取已读正文与告警。"""

import json
from dataclasses import dataclass, field
from typing import Any

from chapterflow.research.state import merge_page_content
from chapterflow.research.verifier import normalize_url


@dataclass
class RetrievalResult:
    """单次或单轮工具执行收集到的正文、标题、搜索词和告警。"""

    pages: dict[str, str] = field(default_factory=dict)   # 只存真正读到的正文，绝不存 snippet
    titles: dict[str, str] = field(default_factory=dict)
    queries: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def merge(self, other: "RetrievalResult") -> None:
        """把另一次检索的结果合并进来，保留同一 URL 的多段正文。"""
        for url, text in other.pages.items():
            self.pages[url] = merge_page_content(self.pages.get(url, ""), text)
        self.titles.update(other.titles)
        self.queries.extend(other.queries)
        self.warnings.extend(other.warnings)


def extract_retrieval(tool_name: str, args: dict[str, Any], output: str) -> RetrievalResult:
    """根据工具返回文本提取正文池，不修改任何原有工具实现。"""
    if output.lstrip().startswith("Error"):
        return RetrievalResult(warnings=[f"{tool_name} 失败：{output}"])

    if tool_name == "web_search":
        query = str(args.get("query", "")).strip()
        queries = [query] if query else []
        try:
            payload = json.loads(output)
        except json.JSONDecodeError:
            return RetrievalResult(queries=queries, warnings=[f"web_search 返回了无法解析的 JSON ({query})"])

        pages: dict[str, str] = {}
        titles: dict[str, str] = {}
        for row in payload.get("results", []):
            if not isinstance(row, dict):
                continue
            url = normalize_url(str(row.get("source_url", "")))
            if not url:
                continue
            title = str(row.get("title", "")).strip()
            content = str(row.get("content", "")).strip()
            if title:
                titles[url] = title
            if content:
                # 只有真正抽取到的正文才入池；snippet 绝不入池
                pages[url] = content
        return RetrievalResult(pages=pages, titles=titles, queries=queries)

    if tool_name == "web_fetch":
        head, _, text = output.partition("\n\n")
        first_line = head.splitlines()[0] if head else ""
        if first_line.startswith("Source: ") and text.strip():
            final_url = normalize_url(first_line.removeprefix("Source: ")) or normalize_url(str(args.get("url", "")))
            if final_url:
                return RetrievalResult(pages={final_url: text})

    return RetrievalResult()
