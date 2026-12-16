"""Step 1 单元测试：验证 chapterflow.research.verifier 的确定性核验逻辑。"""

from chapterflow.research.models import Finding
from chapterflow.research.verifier import (
    build_evidence_pack,
    normalize_text,
    normalize_url,
    verify_excerpt,
)


def test_normalize_url_strips_whitespace_and_fragment() -> None:
    assert normalize_url("  https://example.org/loop#microtasks  ") == "https://example.org/loop"
    assert normalize_url("   ") == ""


def test_normalize_text_collapses_whitespace() -> None:
    raw = "A   task\n\nruns\tbefore   the microtask checkpoint."
    assert normalize_text(raw) == "A task runs before the microtask checkpoint."


def test_verify_excerpt_handles_whitespace_and_rejects_empty() -> None:
    page = "Line one.\n\nA task runs\tbefore the microtask checkpoint.\nLine three."
    assert verify_excerpt("A task runs before the microtask checkpoint.", page) is True
    assert verify_excerpt("Not in the page at all.", page) is False
    # 空字符串或纯空白绝不能通过核验
    assert verify_excerpt("", page) is False
    assert verify_excerpt("   \n\t  ", page) is False


def test_build_evidence_pack_verifies_deduplicates_and_merges_warnings() -> None:
    page_store = {
        "https://example.org/loop#top": "A task runs\nbefore the microtask checkpoint. Microtasks drain completely.",
    }
    page_titles = {
        "https://example.org/loop": "Event Loop Spec",
    }
    raw_findings = [
        # 1. 合法发现（带不同 #fragment，应命中同一网页）
        Finding(
            id="",
            sub_topic="任务顺序",
            claim="宏任务先于微任务检查点执行",
            source_url="https://example.org/loop#tasks",
            excerpt="A task runs before the microtask checkpoint.",
        ),
        # 2. 重复发现（空白不同，应被去重）
        Finding(
            id="",
            sub_topic="任务顺序",
            claim="  宏任务先于微任务检查点执行  ",
            source_url="https://example.org/loop#other",
            excerpt="A task runs before the microtask checkpoint.",
        ),
        # 3. 同一网页的第二条合法发现（应复用同一个 SourceDoc）
        Finding(
            id="",
            sub_topic="微任务清空",
            claim="微任务队列会被一次性清空",
            source_url="https://example.org/loop#microtasks",
            excerpt="Microtasks drain completely.",
        ),
        # 4. 伪造摘录（应被拦截，且记入 warnings）
        Finding(
            id="",
            sub_topic="伪造",
            claim="不存在的结论",
            source_url="https://example.org/loop",
            excerpt="This sentence is fabricated.",
        ),
        # 5. 未读过的网页（应被拦截，且记入 warnings）
        Finding(
            id="",
            sub_topic="未读来源",
            claim="只看过摘要的结论",
            source_url="https://example.org/unread",
            excerpt="Some snippet.",
        ),
    ]

    pack = build_evidence_pack(
        topic="浏览器事件循环",
        research_brief="研究宏任务与微任务执行时机",
        research_on="2026-12-08",
        raw_findings=raw_findings,
        page_store=page_store,
        page_titles=page_titles,
        queries_used=["event loop", "event loop", "microtask"],
        gaps=["渲染帧时机", "渲染帧时机"],
        extra_warnings=["网页抓取超时 1 次"],
    )

    # 只保留 2 条合法且去重后的发现，且共用 1 个 SourceDoc
    assert len(pack.findings) == 2
    assert len(pack.source_docs) == 1
    assert pack.source_docs[0].id == "source_1"
    assert pack.source_docs[0].url == "https://example.org/loop"
    assert pack.source_docs[0].title == "Event Loop Spec"

    assert [f.id for f in pack.findings] == ["finding_1", "finding_2"]
    assert all(f.source_id == "source_1" for f in pack.findings)
    assert all(f.source_url == "https://example.org/loop" for f in pack.findings)

    # 不应原地修改调用方传入的 raw_findings
    assert raw_findings[0].id == ""
    assert raw_findings[0].source_id == ""

    # queries_used / gaps 去重保序
    assert pack.queries_used == ["event loop", "microtask"]
    assert pack.gaps == ["渲染帧时机"]

    # warnings 应同时包含 extra_warnings 和核验阶段拦截产生的告警
    assert "网页抓取超时 1 次" in pack.warnings
    assert any("unread" in w for w in pack.warnings)
    assert any("fabricated" in w or "未在已读页面中找到" in w for w in pack.warnings)
