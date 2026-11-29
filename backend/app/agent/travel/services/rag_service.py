"""Answer travel questions from the local guide corpus."""
import asyncio

from app.agent.travel.services.vector_store import VectorStoreService
from app.agent.model.factory import chat_model
from app.agent.travel.services.rag_evidence import (
    NO_EVIDENCE, evidence_prompt, filter_hits, live_data_notice, parse_evidence_answer,
)
from app.agent.workflows import RagWorkflow


class RagSummaryService:
    def __init__(self):
        self.vector_store = VectorStoreService()
        self.model = chat_model
        self.workflow = RagWorkflow(self)

    async def execute(self, query: str):
        return await self.workflow.execute(query)

    async def rag_summary(self, query: str) -> str:
        if notice := live_data_notice(query):
            return notice
        hits = filter_hits(await asyncio.to_thread(self.vector_store.search_with_score, query, 5))
        if not hits:
            return NO_EVIDENCE
        reply = await self.model.ainvoke(evidence_prompt(query, hits))
        return parse_evidence_answer(reply.content) or NO_EVIDENCE
