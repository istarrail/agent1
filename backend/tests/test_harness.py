import pytest
from app.agent.tracord_agent import TracordAgent
from app.agent.middleware import FAIL_PREFIX
from app.agent.middleware import GIVE_UP_MSG


class FakeSupervisor:
    def __init__(self, content): self.content = content
    async def ainvoke(self, _, **kwargs): return {"messages": [type("Message", (), {"content": self.content})()]}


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


@pytest.mark.parametrize('answers,expected,rounds', [(['', '', ''], GIVE_UP_MSG, 3), ([f'{FAIL_PREFIX}travel_agent::miss', f'{FAIL_PREFIX}operation_agent::error'], GIVE_UP_MSG, 2), (['', 'ok'], 'ok', 2)])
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
