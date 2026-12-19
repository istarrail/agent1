from types import SimpleNamespace
import json

import pytest
from langchain_core.documents import Document

from app.agent.travel.services.rag_evidence import (
    MAX_CONTEXT_CHARS, NO_EVIDENCE, NO_LIVE_DATA, evidence_lines, filter_hits, parse_evidence_answer,
)
from app.agent.travel.services.rag_service import RagSummaryService
from app.agent.travel.services.guide_retrieval import GuideRetriever


def test_hybrid_can_recover_a_lexical_hit_and_keep_citation_metadata():
    doc = Document(page_content="故宫博物院：明清皇家宫殿。", metadata={
        "doc_id": "beijing", "chunk_id": "palace", "source": "guide.txt", "city": "北京",
    })
    collection = SimpleNamespace(get=lambda **_: {
        "ids": ["palace"], "documents": [doc.page_content], "metadatas": [doc.metadata],
    })
    retriever = GuideRetriever(lambda *_: [(doc, .9)], collection)
    assert retriever.retrieve("北京故宫博物院", "dense") == []
    for strategy in ("hybrid", "hybrid_rerank"):
        passages = retriever.retrieve("北京故宫博物院", strategy)
        answer, citations = parse_evidence_answer('{"line":1}', evidence_lines(passages))
        assert answer == doc.page_content and citations[0]["chunk_id"] == "palace"
        assert retriever.retrieve("完全无关", strategy) == []


@pytest.mark.parametrize("query", ["北京故宫明天的实时余票是多少？", "武汉未来24小时的降雨量是多少？"])
async def test_live_questions_never_use_static_guide(query):
    service = RagSummaryService.__new__(RagSummaryService)
    assert await service.rag_summary(query) == NO_LIVE_DATA


async def test_related_unanswerable_passages_are_filtered_and_refused():
    def retrieve(query, k):
        assert k == 5
        return [(Document(page_content="故宫在北京"), 0.2),
                (Document(page_content="不相关的内容"), 0.69)]

    async def invoke(prompt, **_):
        assert "故宫在北京" in prompt
        assert "不相关的内容" not in prompt
        return SimpleNamespace(content='{"line":0}')

    service = RagSummaryService.__new__(RagSummaryService)
    service.vector_store = SimpleNamespace(search_with_score=retrieve)
    service.retriever = GuideRetriever(retrieve, None)
    service.strategy = "dense"
    service.model = SimpleNamespace(ainvoke=invoke)
    assert await service.rag_summary("这份攻略是否写了故宫纸质地图的领取地点？") == NO_EVIDENCE


@pytest.mark.parametrize("ref", [1, 2, True, 0])
async def test_rag_result_preserves_only_verified_citations(ref):
    doc = Document(page_content="故宫是明清皇家宫殿。", metadata={
        "doc_id": "guide", "chunk_id": "chunk", "source": r"D:\private\guide.txt", "title": "北京",
    })

    async def invoke(_, **kwargs):
        assert kwargs["response_format"]["type"] == "json_schema"
        return SimpleNamespace(content=json.dumps({"line": ref}))

    service = RagSummaryService.__new__(RagSummaryService)
    service.vector_store = SimpleNamespace(search_with_score=lambda *_: [(doc, .2)])
    service.retriever = GuideRetriever(service.vector_store.search_with_score, None)
    service.strategy = "dense"
    service.model = SimpleNamespace(ainvoke=invoke)
    result = await service.execute("故宫是什么？")
    if type(ref) is int and ref == 1:
        assert result.status == "success"
        assert result.citations == [{"doc_id": "guide", "chunk_id": "chunk", "source": "guide.txt",
                                     "title": "北京", "quote": doc.page_content}]
    else:
        assert result.status == "no_solution" and result.citations == []


def test_quote_must_come_from_text_visible_to_model():
    doc = Document(page_content="甲" * MAX_CONTEXT_CHARS + "只能从原始全文看到",
                   metadata={"doc_id": "guide", "chunk_id": "chunk", "source": "guide.txt"})
    passages = filter_hits([(doc, .2)])
    assert sum(len(d.page_content) for d in passages) == MAX_CONTEXT_CHARS
    lines = evidence_lines(passages)
    assert all("只能从原始全文看到" not in line for _, line in lines)
    assert parse_evidence_answer('{"line":2}', lines) is None


@pytest.mark.parametrize(("query", "supported", "unrelated"), [
    ("行李寄存怎么收费？", "行李寄存每件10元。", "景区门票10元。"),
    ("博物馆几点开放？", "每日9点开放。", "馆内有九个展厅。"),
    ("团队预约提前几天？", "团队需提前三天预约。", "团队请提前预约。"),
    ("无障碍洗手间在哪里？", "无障碍卫生间在北门旁。", "南门有普通卫生间。"),
    ("英语导览怎么预约？", "英文导览可在官网预约。", "提供英文讲解。"),
    ("导览图在哪儿领取？", "地图可在游客中心领取。", "游客中心位于正门旁。"),
])
async def test_verified_quote_must_address_requested_detail(query, supported, unrelated):
    from app.agent.travel.services.rag_service import answer_from_lines

    async def choose_first(*args, **kwargs):
        return SimpleNamespace(content='{"line":1}')

    model = SimpleNamespace(ainvoke=choose_first)
    for quote in (unrelated, supported):
        doc = Document(page_content=quote, metadata={"doc_id": "d", "chunk_id": "c", "source": "guide"})
        answer, citations = await answer_from_lines(model, query, evidence_lines([doc]))
        if quote == supported:
            assert answer == quote == citations[0]["quote"]
        else:
            assert (answer, citations) == (NO_EVIDENCE, [])
