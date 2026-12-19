"""Answer travel questions from the local guide corpus."""
import asyncio
import os

from app.agent.travel.services.vector_store import VectorStoreService
from app.agent.model.factory import chat_model
from app.agent.travel.services.rag_evidence import (
    EVIDENCE_RESPONSE_FORMAT, NO_EVIDENCE, evidence_lines, evidence_prompt,
    live_data_notice, parse_evidence_answer,
)
from app.agent.travel.services.guide_retrieval import DEFAULT_STRATEGY, STRATEGIES, GuideRetriever
from app.agent.workflows import RagWorkflow


async def answer_from_lines(model, query, lines):
    if not lines:
        return NO_EVIDENCE, []
    reply = await model.ainvoke(evidence_prompt(query, lines), response_format=EVIDENCE_RESPONSE_FORMAT, max_tokens=48)
    return parse_evidence_answer(reply.content, lines, query=query) or (NO_EVIDENCE, [])


class RagSummaryService:
    def __init__(self):
        self.vector_store = VectorStoreService()
        self.model = chat_model
        self.retriever = GuideRetriever(self.vector_store.search_with_score, self.vector_store.vector_store)
        self.strategy = os.getenv("TRACORD_GUIDE_RETRIEVAL", DEFAULT_STRATEGY)
        if self.strategy not in STRATEGIES:
            raise ValueError("TRACORD_GUIDE_RETRIEVAL must be dense, hybrid, or hybrid_rerank")

    async def execute(self, query: str):
        return await RagWorkflow(self).execute(query)

    async def rag_summary(self, query: str) -> str:
        return (await self.execute(query)).message

    async def retrieve_answer(self, query: str):
        if notice := live_data_notice(query):
            return notice, []
        hits = await asyncio.to_thread(self.retriever.retrieve, query, self.strategy)
        return await answer_from_lines(self.model, query, evidence_lines(hits))
