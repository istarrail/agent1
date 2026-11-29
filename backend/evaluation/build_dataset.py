"""Build the versioned fixed evaluation set (150 intent/slot, 40 plan, 50 RAG)."""
import json
from pathlib import Path

ROOT = Path(__file__).parent / "datasets" / "v1"
CITIES = ["北京", "上海", "广州", "深圳", "杭州", "成都", "重庆", "南京", "武汉", "长沙"]


def dump(name, rows):
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / name).open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def intent_slots():
    rows = []
    for i in range(50):
        start, target = CITIES[i % 10], CITIES[(i + 3) % 10]
        days, budget, people = i % 5 + 1, 1500 + i * 100, i % 4 + 1
        rows.append({"id": f"is-plan-{i+1:03}", "query": f"{people}个人从{start}去{target}玩{days}天，预算{budget}元", "intent": "travel_agent", "slots": {"start_city": start, "target_city": target, "days": days, "budget": budget, "people_number": people}})
    for i in range(50):
        city, amount = CITIES[i % 10], 20 + i * 3
        rows.append({"id": f"is-op-{i+1:03}", "query": f"我在{city}打车花了{amount}元，帮我记账", "intent": "operation_agent", "slots": {}})
    chats = ["今天心情不错", "你是谁", "给我讲个笑话", "最近有点累", "早上好", "晚安", "谢谢你", "你会做什么", "陪我聊聊天", "我想休息一下"]
    for i in range(50):
        rows.append({"id": f"is-chat-{i+1:03}", "query": chats[i % len(chats)], "intent": "chat_agent", "slots": {}})
    return rows


def plans():
    return [{"id": f"plan-{i+1:03}", "query": f"从{CITIES[i%10]}到{CITIES[(i+2)%10]}旅行{i%4+1}天，{i%3+1}人，预算{2000+i*150}元", "constraints": {"days": i%4+1, "people": i%3+1, "budget": 2000+i*150, "max_budget_overrun_ratio": 0.0, "allow_time_conflict": False}} for i in range(40)]


def rag():
    topics = ["景点", "美食", "交通", "住宿", "避坑"]
    return [{"id": f"rag-{i+1:03}", "query": f"{CITIES[i%10]}有哪些值得了解的{topics[i%5]}信息？", "relevant_ids": [f"doc-{CITIES[i%10]}-{topics[i%5]}"]} for i in range(50)]


if __name__ == "__main__":
    from evaluation.build_v2 import build
    build()
