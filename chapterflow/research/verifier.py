from urllib.parse import urldefrag

from chapterflow.research.models import EvidencePack, Finding, SourceDoc


def normalize_url(url:str) -> str:
    """规范化URL，处理常见变体。"""

    cleaned = url.strip()
    if not cleaned:
        return ""
    
    return urldefrag(cleaned).url

def normalize_text(text:str) -> str:
    """规范化文本，处理常见变体。"""
    return " ".join(text.split())

def verify_excerpt(expert:str, page_text:str) -> bool:
    """验证原文是不是在已读页面中"""
    cleaned_expert = normalize_text(expert)
    if not cleaned_expert:
        return False
    cleaned_page = normalize_text(page_text)
    return cleaned_expert in cleaned_page

def build_evidence_pack(
    *,
    topic: str,
    research_brief: str,
    research_on: str,
    raw_findings: list[Finding],
    page_store:dict[str, str],
    page_titles:dict[str, str] | None = None,
    queries_used: list[str] | None = None,
    gaps: list[str] | None = None,
    extra_warnings: list[str] | None = None,
) -> EvidencePack:
    """构建证据包"""

    # 1. 预处理已读页面库：统一规范化 URL，并提前把正文做空白归一化
    normalized_pages: dict[str, str] = {}
    for url, text in page_store.items():
        cleaned_url = normalize_url(url)
        if not cleaned_url or not text.strip():
            continue
        normalized_pages[normalize_url(url)] = normalize_text(text)
    
    normalized_page_titles: dict[str, str] = {}
    if page_titles:
        for url,title in page_titles.items():
            cleaned_url = normalize_url(url)
            if not cleaned_url or not title.strip():
                continue
            normalized_page_titles[cleaned_url] = normalize_text(title)

    # 2. 逐条核验 raw_findings，并按需登记 SourceDoc
    url_to_source: dict[str, SourceDoc] = {}
    verified_findings: list[Finding] = []
    seen_pairs: set[tuple[str, str]] = set() #去重claim
    warnings: list[str] = []
    for finding in raw_findings:
        clean_url = normalize_url(finding.source_url)
        page_text = normalized_pages.get(clean_url)

        if page_text is None:
            warnings.append(f"已舍弃来源 {finding.source_url}：未在已读页面中找到")
            continue

        if not verify_excerpt(finding.excerpt, page_text):
            warnings.append(f"已舍弃来源 {finding.source_url}：原文摘要 {finding.excerpt} 未在已读页面中找到")
            continue
        
        duplicate = (clean_url, normalize_text(finding.claim).casefold())
        if duplicate in seen_pairs:
            continue
        
        seen_pairs.add(duplicate)
        
        source = url_to_source.get(clean_url)
        if source is None:
            source = SourceDoc(
                id=f"source_{len(url_to_source)+1}",
                url=clean_url,
                title=normalized_page_titles.get(clean_url, ""),
            )
            url_to_source[clean_url] = source
        
        verified_findings.append(
            finding.model_copy(
                update={
                    "id": f"finding_{len(verified_findings)+1}",
                    "source_id": source.id,
                    "source_url": clean_url,
                }
            )
        )
    warnings.extend(extra_warnings or [])
    final_gaps = list(dict.fromkeys(gaps or []))
    warnings = list(dict.fromkeys(warnings))
    queries_used = list(dict.fromkeys(queries_used or []))

    return EvidencePack(
        topic=topic,
        research_brief=research_brief,
        research_on=research_on,
        findings=verified_findings,
        source_docs=list(url_to_source.values()),
        gaps=final_gaps,
        warnings=warnings,
        queries_used=queries_used,
    )
