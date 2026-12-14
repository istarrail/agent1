"""智能记账工具: 用LangGraph自动处理城市点亮+旅行创建+记账"""
from langchain_core.tools import tool                      # 把函数变成LangChain能识别的"按钮"
from app.agent.utils.logger_handler import logger          # 打日志用
from app.agent.contracts import AgentResult, AgentStatus, legacy_message
from app.agent.operation.schemas.bills import BillInput, BillItem  # 按钮参数格式(city_name, bills)
from app.services.smart_billing import SmartBillingService
from fastapi import HTTPException


def smart_add_bill_tool(billing: SmartBillingService | None):
    @tool(
        args_schema=BillInput,
        return_direct=True,
        description="当用户需要记录消费时使用。例如：吃饭花了50，打车30，酒店500。支持一次记录多笔消费（如：吃饭两百住宿七百门票90）。工具会自动关联该城市最新旅行。如果城市未点亮会自动点亮，无需用户手动操作。",
    )
    async def add_bill(
        city_name: str,
        bills: list[BillItem],
    ) -> str:
        try:
            if billing is None:
                return legacy_message(AgentResult(AgentStatus.TOOL_ERROR, "记账服务暂时不可用。",
                                                  code="billing_unavailable", retryable=True))
            return await billing.record(city_name, bills)
        except HTTPException as error:
            status = AgentStatus.CLARIFICATION if error.status_code == 400 else AgentStatus.TOOL_ERROR
            return legacy_message(AgentResult(status, f"记账未完成：{error.detail}。", code="billing_rejected"))
        except Exception as e:
            logger.warning("[SmartBill] write_failed type=%s", type(e).__name__)
            return legacy_message(AgentResult(
                AgentStatus.TOOL_ERROR, "记账未确认成功。请检查账单，或使用同一次提交重试。",
                code="billing_write_failed", retryable=True,
            ))

    return add_bill
