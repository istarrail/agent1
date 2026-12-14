from typing import Annotated
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from app.agent.contracts import AgentResult, AgentStatus, legacy_message
from app.agent.travel.services.rag_service import RagSummaryService
from app.agent.travel.services.rag_evidence import live_data_notice

rag = None

async def run_rag(query: str) -> AgentResult:
    global rag
    if notice := live_data_notice(query):
        return AgentResult(AgentStatus.NO_SOLUTION, message=notice, code="insufficient_evidence")
    if rag is None:
        rag = RagSummaryService()
    return await rag.execute(query)


@tool(
    description="回答旅行攻略类问题：某地有什么景点、美食推荐、避雷、注意事项等。用户只是问信息、没有要求规划行程时调用。",
    return_direct=True
)
async def rag_summary(state: Annotated[dict, InjectedState()]) -> str:
    msgs = state.get("messages", [])
    return legacy_message(await run_rag(msgs[0].content if msgs else ""))
