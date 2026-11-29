from typing import Annotated
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from app.agent.travel.services.rag_service import RagSummaryService
from app.agent.travel.services.rag_evidence import live_data_notice

rag = None

# rag检索工具：原话从 state 透传，避免模型转述失真（与 travel_plan 一致）
@tool(
    description="回答旅行攻略类问题：某地有什么景点、美食推荐、避雷、注意事项等。用户只是问信息、没有要求规划行程时调用。",
    return_direct=True
)
async def rag_summary(state: Annotated[dict, InjectedState()]) -> str:
    global rag
    msgs = state.get("messages", [])
    query = msgs[0].content if msgs else ""
    if notice := live_data_notice(query):
        return notice
    if rag is None:
        rag = RagSummaryService()
    return await rag.rag_summary(query)
