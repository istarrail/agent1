"""
旅行规划工具: 调规划工作流生成行程单, return_direct 直接作为最终答案
不接收 query 参数, 用 InjectedState 从 state 读用户原始消息, 避免 LLM 改写
返回值: ⟦PLAN⟧{精简JSON}⟦/PLAN⟧ (前端时间轴卡片数据)
资料不够或约束无解时直接向用户反馈。
"""
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Annotated
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from app.agent.contracts import legacy_message
from app.agent.workflows import TravelPlanWorkflow

workflow = TravelPlanWorkflow()
planning_runner: ContextVar[Callable[[str], Awaitable[str]] | None] = ContextVar("planning_runner", default=None)


async def run_travel_plan(query: str, **kwargs) -> str:
    return legacy_message(await workflow.execute(query, **kwargs))


@tool(description="根据用户的旅行需求生成行程规划。用户提到想去某地玩/旅行/规划时调用。", return_direct=True)
async def travel_plan(state: Annotated[dict, InjectedState()]) -> str:
    msgs = state.get("messages", [])
    run = planning_runner.get() or run_travel_plan
    return await run(msgs[0].content if msgs else "")
