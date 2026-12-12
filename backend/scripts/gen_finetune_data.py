"""Export small ShareGPT-format examples using the deployed tool schemas."""

import argparse
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from langchain_core.utils.function_calling import convert_to_openai_tool

from app.agent.operation.tools.bills import bill_tools
from app.agent.operation.tools.cities import city_tools
from app.agent.operation.tools.smart_bill import smart_add_bill_tool
from app.agent.tracord_agent import build_supervisor_tools
from app.agent.travel.tools.rag import rag_summary
from app.agent.travel.tools.travel_plan import travel_plan
from app.agent.utils.prompt_loader import load_prompt


def sample(role, tools, query, reply, *, tool=None, arguments=None, observation=None):
    messages = [{"from": "human", "value": query}]
    if tool:
        messages.extend([
            {"from": "function_call", "value": json.dumps(
                {"name": tool, "arguments": arguments or {}}, ensure_ascii=False,
            )},
            {"from": "observation", "value": observation},
        ])
    messages.append({"from": "gpt", "value": reply})
    schemas = [convert_to_openai_tool(item)["function"] for item in tools]
    return {
        "system": load_prompt(role),
        "tools": json.dumps(schemas, ensure_ascii=False) if schemas else "",
        "messages": messages,
    }


def build_examples():
    supervisor = build_supervisor_tools(None, None, None)
    travel = [travel_plan, rag_summary]
    operation = [*city_tools(None, 1), bill_tools(None, None, 1), smart_add_bill_tool(None)]
    return [
        sample("intent", supervisor, "从昆明去大理玩两天，帮我安排行程。", "请补充出行人数和总预算。",
               tool="travel_agent_tool", observation="请补充出行人数和总预算。"),
        sample("travel", travel, "帮我设计五天的桂林行程。", "请补充出发地、人数和总预算。",
               tool="travel_plan", observation="请补充出发地、人数和总预算。"),
        sample("operation", operation, "查一下厦门的账单。", "该城市暂无账单记录。",
               tool="get_bills", arguments={"city_name": "厦门"}, observation="该城市暂无账单记录。"),
        sample("chat", [], "我今天想先休息一下。", "那就先休息，等有精力了再安排出行。"),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=BASE / "evaluation/results/finetune-examples.jsonl")
    args = parser.parse_args()
    examples = build_examples()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        for row in examples:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"Exported {len(examples)} examples to {args.output}")


if __name__ == "__main__":
    main()
