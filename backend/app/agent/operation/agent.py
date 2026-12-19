"""操作 agent：点亮城市 + 记账 + 查账单"""
from langchain.agents import create_agent
from langchain.agents.middleware import wrap_model_call
from langchain.agents.middleware.types import ModelResponse
from langchain_core.messages import AIMessage
from pydantic import ValidationError
from app.agent.contracts import AgentResult, AgentStatus, legacy_message
from app.agent.operation.schemas.bills import BillInput
from app.agent.model.factory import chat_model
from app.agent.middleware import log_before_model, monitor_tool
from app.agent.utils.prompt_loader import load_prompt
from app.agent.operation.tools.cities import city_tools
from app.agent.operation.tools.bills import bill_tools
from app.agent.operation.tools.smart_bill import smart_add_bill_tool
from app.agent.policy import ToolPolicy
from app.agent.router import Intent, IntentRouter


@wrap_model_call
async def validate_bill_calls(request, handler):
    """Reject a malformed batch before LangGraph dispatches parallel tools."""
    query = request.messages[0].content if request.messages else None
    read_only = isinstance(query, str) and IntentRouter().classify(query).intent is Intent.BILL_QUERY
    if read_only:
        request = request.override(tools=[tool for tool in request.tools if tool.name == "get_bills"])
    else:
        # Only the explicit city route owns lighting. Do not let a fallback model
        # mutate city records on a query or an unrelated request.
        request = request.override(tools=[tool for tool in request.tools if tool.name != "light_city"])
    response = await handler(request)
    for message in response.result:
        if not isinstance(message, AIMessage):
            continue
        calls = message.tool_calls
        if read_only and any(call["name"] != "get_bills" for call in calls):
            text = legacy_message(AgentResult(
                AgentStatus.TOOL_ERROR, "查账请求未执行写入，请重新查询。", code="invalid_bill_query_tool",
            ))
            return ModelResponse(result=[AIMessage(content=text)])
        if any(call["name"] == "light_city" for call in calls) and not any(
            call["name"] == "add_bill" for call in calls
        ):
            text = legacy_message(AgentResult(
                AgentStatus.CLARIFICATION, "未点亮城市，请明确指定城市。", code="city_confirmation_required",
            ))
            return ModelResponse(result=[AIMessage(content=text)])
        if not any(call.get("name") == "add_bill" for call in calls + message.invalid_tool_calls):
            continue
        ids = {call.get("id") for call in calls}
        if (len(response.result) == 1 and not message.invalid_tool_calls
                and len(ids) == len(calls) and all(ids)
                and all(call["name"] == "add_bill" for call in calls)):
            try:
                for call in calls:
                    BillInput.model_validate(call["args"])
            except ValidationError:
                pass
            else:
                return response
        text = legacy_message(AgentResult(
            AgentStatus.CLARIFICATION, "这批消费未写入。请核对城市和金额，并将其他操作分开发送。",
            code="billing_invalid_batch",
        ))
        return ModelResponse(result=[AIMessage(content=text)])
    return response


def build_operation_agent(city_service, trip_service, bill_service, user_id, *, billing=None):
    ToolPolicy.require_user(user_id)
    city = city_tools(city_service, user_id)
    get_bills = bill_tools(bill_service, trip_service, user_id)
    add_bill = smart_add_bill_tool(billing)
    return create_agent(
        model=chat_model,
        tools=[*city, add_bill, get_bills],
        system_prompt=load_prompt("operation"),
        middleware=[log_before_model, validate_bill_calls, monitor_tool],
    )
