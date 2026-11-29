from types import SimpleNamespace

from app.agent.travel.services.rag_evidence import NO_EVIDENCE, NO_LIVE_DATA
from app.agent.travel.services.rag_service import RagSummaryService


async def test_live_ticket_question_never_uses_static_guide():
    service = RagSummaryService.__new__(RagSummaryService)
    assert await service.rag_summary("北京故宫明天的实时余票是多少？") == NO_LIVE_DATA


async def test_related_unanswerable_passages_are_filtered_and_refused():
    def retrieve(query, k):
        assert k == 5
        return [(SimpleNamespace(page_content="故宫在北京"), 0.2),
                (SimpleNamespace(page_content="不相关的内容"), 0.69)]

    async def invoke(prompt):
        assert "故宫在北京" in prompt
        assert "不相关的内容" not in prompt
        return SimpleNamespace(content='{"answerable":false,"answer":""}')

    service = RagSummaryService.__new__(RagSummaryService)
    service.vector_store = SimpleNamespace(search_with_score=retrieve)
    service.model = SimpleNamespace(ainvoke=invoke)
    assert await service.rag_summary("这份攻略是否写了故宫纸质地图的领取地点？") == NO_EVIDENCE
