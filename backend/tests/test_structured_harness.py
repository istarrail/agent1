import pytest
from httpx import ReadTimeout
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from app.agent.contracts import AgentStatus, stream_results
from app.agent.observability import recovery_sink
from app.agent.tracord_agent import build_supervisor_tools, TracordAgent
from app.agent.results import failure
from app.agent.middleware import FAIL_PREFIX, ANSWER_PREFIX


class Child:
    def __init__(self, messages): self.messages = messages
    async def ainvoke(self, *args, **kwargs): return {'messages': self.messages}


async def test_natural_language_failure_words_do_not_trigger_retry():
    child = Child([AIMessage(content='这里介绍如何避免规划失败，不代表本次失败')])
    tool = build_supervisor_tools(child, child, child)[0]
    result = await tool.ainvoke({'state': {'messages': [AIMessage(content='query')]}})
    assert result.startswith(ANSWER_PREFIX)


async def test_structured_failure_survives_child_paraphrase():
    child = Child([ToolMessage(content=failure('rag_miss', 'no evidence'), tool_call_id='1'), AIMessage(content='我可以帮你')])
    tool = build_supervisor_tools(child, child, child)[0]
    result = await tool.ainvoke({'state': {'messages': [AIMessage(content='query')]}})
    assert result.startswith(FAIL_PREFIX)


async def test_harness_off_does_not_retry(monkeypatch):
    agent = TracordAgent.__new__(TracordAgent)
    agent.harness = False
    calls = []
    def make(**kwargs):
        calls.append(kwargs)
        return Child([AIMessage(content='')])
    monkeypatch.setattr(agent, '_make_supervisor', make)
    _ = [part async for part in agent.execute_stream('query')]
    assert len(calls) == 1


class ScriptedChild:
    def __init__(self, *outcomes):
        self.outcomes = iter(outcomes)
        self.calls = 0

    async def ainvoke(self, *_args, **_kwargs):
        self.calls += 1
        outcome = next(self.outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return {"messages": [AIMessage(content=outcome)]}


@pytest.mark.parametrize("name", ["travel", "operation", "chat"])
async def test_supervisor_retries_the_same_child_before_reselection(name):
    child = ScriptedChild(ReadTimeout("first call"), "recovered")
    tools = build_supervisor_tools(child, child, child)
    selected = next(tool for tool in tools if tool.name == f"{name}_agent_tool")
    recovery = []
    token = recovery_sink.set(recovery.append)
    try:
        result = await selected.ainvoke({"state": {"messages": [AIMessage(content="query")]}})
    finally:
        recovery_sink.reset(token)
    assert result == ANSWER_PREFIX + "recovered"
    assert child.calls == 2
    assert recovery == ["child_timeout_retry"]


@pytest.mark.parametrize(
    ("enabled", "retry_timeouts", "errors", "expected", "calls"),
    [
        (True, True, (TimeoutError(), TimeoutError()), FAIL_PREFIX + "travel_agent::child_timeout", 2),
        (True, True, (RuntimeError("timeout"),), FAIL_PREFIX + "travel_agent::child_error", 1),
        (True, False, (TimeoutError(),), FAIL_PREFIX + "travel_agent::child_error", 1),
        (False, True, (TimeoutError(),), FAIL_PREFIX + "travel_agent::child_error", 1),
    ],
)
async def test_supervisor_child_retry_budget_and_failure_type(enabled, retry_timeouts, errors, expected, calls):
    child = ScriptedChild(*errors)
    selected = build_supervisor_tools(
        child, child, child, use_harness=enabled, retry_child_timeouts=retry_timeouts,
    )[0]
    assert await selected.ainvoke({"state": {"messages": [AIMessage(content="query")]}}) == expected
    assert child.calls == calls


@pytest.mark.parametrize("recover", [True, False])
async def test_direct_route_retries_one_timeout(recover):
    child = ScriptedChild(TimeoutError(), "recovered" if recover else TimeoutError())
    agent = TracordAgent(None, None, None, 1, children=dict.fromkeys(("travel", "chat", "operation"), child))
    outcomes = {}
    token = stream_results.set(outcomes)
    try:
        response = "".join([part async for part in agent.execute_stream("你好")])
    finally:
        stream_results.reset(token)
    assert child.calls == 2
    if recover:
        assert response == "recovered"
    else:
        assert outcomes[response].status is AgentStatus.TOOL_ERROR


@pytest.mark.parametrize("direct", [True, False])
async def test_timeout_after_operation_tool_does_not_replay_or_reroute(direct):
    writes = []

    @tool
    async def add_entry() -> str:
        """Simulate a committed business write."""
        writes.append("committed")
        return "entry saved"

    class ModelWithTimeout(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        async def _agenerate(self, messages, *args, **kwargs):
            if any(isinstance(message, ToolMessage) for message in messages):
                raise TimeoutError("response lost after commit")
            return await super()._agenerate(messages, *args, **kwargs)

    operation = create_agent(
        ModelWithTimeout(responses=[AIMessage(content="", tool_calls=[
            {"name": "add_entry", "args": {}, "id": "write-one"},
        ])]),
        tools=[add_entry],
    )
    router_model = ModelWithTimeout(responses=[AIMessage(content="", tool_calls=[
        {"name": "operation_agent_tool", "args": {}, "id": "route-one"},
    ])])
    fallback = ScriptedChild("unexpected fallback")
    agent = TracordAgent(None, None, None, 1, model=router_model, children={
        "travel": fallback, "operation": operation, "chat": fallback,
    })
    outcomes, recovery = {}, []
    result_token = stream_results.set(outcomes)
    recovery_token = recovery_sink.set(recovery.append)
    try:
        query = "记一笔杭州餐饮28元" if direct else "这笔杭州的饭钱是28块"
        response = "".join([part async for part in agent.execute_stream(query)])
    finally:
        recovery_sink.reset(recovery_token)
        stream_results.reset(result_token)
    assert writes == ["committed"]
    assert fallback.calls == 0
    assert not recovery
    assert outcomes[response].status is AgentStatus.TOOL_ERROR
    assert outcomes[response].code == "operation_outcome_unknown"
    assert outcomes[response].retryable is False


@pytest.mark.parametrize("unexpected", ["add_bill", "light_city"])
async def test_history_query_cannot_invoke_writes(monkeypatch, unexpected):
    from app.agent.operation import agent as operation

    exposed = []

    class QueryModel(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            exposed.extend(tool.name for tool in tools)
            return self

    args = ({"city_name": "成都", "bills": [{"amount": 72, "category": 2}]}
            if unexpected == "add_bill" else {"city_names": ["成都"]})
    monkeypatch.setattr(operation, "chat_model", QueryModel(responses=[
        AIMessage(content="", tool_calls=[{"id": "bad", "name": unexpected, "args": args}]),
    ]))
    child = operation.build_operation_agent(None, None, None, 1)
    outcomes = {}
    token = stream_results.set(outcomes)
    try:
        result = await child.ainvoke({"messages": [{"role": "user", "content": "上次去成都花了多少钱？"}]})
    finally:
        stream_results.reset(token)
    assert exposed == ["get_bills"]
    assert not any(isinstance(message, ToolMessage) for message in result["messages"])
    assert outcomes[result["messages"][-1].content].code == "invalid_bill_query_tool"
