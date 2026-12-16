import pytest
from langchain_core.messages import AIMessage

from tests.integration.test_book_completion import Provider, make


@pytest.mark.asyncio
async def test_first_generation_rejects_many_brief_chapters_and_requests_one(tmp_path):
    from tests.fakes.book_sources import documents
    from tests.integration.test_book_completion import CompletionSandbox

    data = documents()
    for key in ("02", "03", "04", "05", "06", "07"):
        data.update({path: value for path, value in documents(key).items() if not path.endswith("work/book.json")})
    data["/workspace/work/book.json"] = {"chapters": ["01", "02", "03", "04", "05", "06", "07"]}
    sandbox = CompletionSandbox(data)

    async def repair(kwargs):
        assert "initial_chapter_scope" in str(kwargs["messages"])
        import json
        sandbox.files["/workspace/work/book.json"] = json.dumps({"chapters": ["01"]})
        return AIMessage(content="先交付完整第一章")

    agent, store, _, provider = await make(tmp_path, sandbox=sandbox, provider=Provider([AIMessage(content="七章完成"), repair]))
    try:
        await agent.process_direct("生成", sandbox.session, required_output="book")
        assert len(provider.calls) == 2
        assert len((await store.get_book_catalog("1" * 32))["chapters"]) == 1
    finally:
        await agent.close()
