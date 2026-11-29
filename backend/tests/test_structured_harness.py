from langchain_core.messages import AIMessage, ToolMessage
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
