import pytest
from langchain_core.messages import AIMessage, ToolMessage
from app.agent.tracord_agent import TracordAgent
from app.agent.middleware import ANSWER_PREFIX, FAIL_PREFIX
from app.agent.middleware import GIVE_UP_MSG


class FakeSupervisor:
    def __init__(self, content): self.content = content
    async def ainvoke(self, _, **kwargs):
        if not self.content:
            return {"messages": [AIMessage(content="")]}
        failed = self.content.startswith(FAIL_PREFIX)
        agent = self.content.split("::")[1] if failed else "chat_agent"
        name = agent + "_tool"
        return {"messages": [
            AIMessage(content="", tool_calls=[{"id": "call", "name": name, "args": {}}]),
            ToolMessage(content=self.content if failed else ANSWER_PREFIX + self.content,
                        name=name, tool_call_id="call"),
        ]}


@pytest.mark.asyncio
async def test_harness_excludes_failed_agent_then_returns_success(monkeypatch):
    agent = TracordAgent.__new__(TracordAgent)
    seen = []
    def make(exclude=None):
        seen.append(set(exclude or []))
        return FakeSupervisor(f"{FAIL_PREFIX}travel_agent::miss" if not exclude else "最终回答")
    monkeypatch.setattr(agent, "_make_supervisor", make)
    chunks = [chunk async for chunk in agent.execute_stream("测试")]
    assert "travel_agent" in seen[1]
    assert "".join(chunks) == "最终回答"


@pytest.mark.parametrize('answers,expected,rounds', [
    (['', ''], '暂时无法确认助手已执行请求，请重新描述你的需求。', 2),
    ([f'{FAIL_PREFIX}travel_agent::miss', f'{FAIL_PREFIX}operation_agent::error'], GIVE_UP_MSG, 2),
    (['', 'ok'], 'ok', 2),
])
async def test_harness_empty_failure_and_exhaustion(monkeypatch, answers, expected, rounds):
    agent = TracordAgent.__new__(TracordAgent)
    calls = []
    def make(exclude=None):
        calls.append(exclude)
        return FakeSupervisor(answers[len(calls)-1])
    monkeypatch.setattr(agent, '_make_supervisor', make)
    assert ''.join([part async for part in agent.execute_stream('query')]) == expected
    assert len(calls) == rounds


async def test_harness_exception_returns_controlled_reply(monkeypatch):
    agent = TracordAgent.__new__(TracordAgent)
    class Broken:
        async def ainvoke(self, *args, **kwargs): raise RuntimeError('offline')
    monkeypatch.setattr(agent, '_make_supervisor', lambda **_: Broken())
    assert '处理时出了点问题' in ''.join([part async for part in agent.execute_stream('query')])
