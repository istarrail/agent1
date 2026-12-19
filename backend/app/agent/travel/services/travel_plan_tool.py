"""
旅行规划 — 小模型槽位填充 → 规划引擎搜索 → JSON/API 数据源
搜索内核: planner_engine.py, 依据 docs/planner_engine_spec.md 独立实现
数据层: 本地 JSON 优先 → 高德/12306/RollingGo API 兜底
"""

import asyncio
import time
from datetime import date, datetime, timedelta
from typing import TypedDict

import pandas as pd
from langgraph.graph import END, START, StateGraph
from app.agent.observability import report_progress, stage
from app.agent.travel.data_source.data_sources import CHINA_TIME
from app.agent.utils.logger_handler import logger
from app.agent.travel.services import planner_engine
from app.agent.travel.services.planner_engine import Planner, activity_cost, sleep_ok

REQUEST_LIMIT = 120.0
DATA_LIMIT = 25.0
SOURCE_LABELS = {"attractions": "景点", "restaurants": "餐饮", "accommodations": "住宿",
                 "outbound": "去程铁路", "return": "返程铁路"}

# ═══════════════ 数据加载 ═══════════════

#加载规划所需数据(景点/餐厅/酒店/城际交通), 供规划引擎使用
async def load_data(cons, timeout=DATA_LIMIT):
    from app.agent.travel.data_source.data_sources import (
        load_attractions, load_restaurants, load_hotels, load_transport
    )
    city = cons.get("target_city", "")
    start_city = cons.get("start_city", "")
    # 目的地没填出来, 不调API, 避免浪费额度
    if not city or city == "?":
        return {"attractions": pd.DataFrame(), "restaurants": pd.DataFrame(),
                "accommodations": pd.DataFrame(), "intercity_transport": pd.DataFrame()}

    sources = {"attractions": load_attractions(city), "restaurants": load_restaurants(city)}
    if cons["days"] > 1:
        sources["accommodations"] = load_hotels(city, max_price=cons["budget"])
    if start_city != city:
        sources["outbound"] = load_transport(start_city, city, cons.get("departure_date"))
        sources["return"] = load_transport(city, start_city, cons.get("return_date"))
    async def fetch(source, query):
        try:
            async with asyncio.timeout(timeout):
                frame = await query
            return source, frame, frame.attrs.get("source_reason") or ("empty" if frame.empty else None)
        except TimeoutError:
            return source, pd.DataFrame(), "timeout"
        except Exception as error:
            logger.warning("[planning_data] source=%s type=%s", source, type(error).__name__)
            return source, pd.DataFrame(), "unavailable"

    data, issues = {}, {}
    for source, frame, reason in await asyncio.gather(*(fetch(key, query) for key, query in sources.items())):
        data[source] = frame
        if reason:
            issues[source] = reason
    data["source_issues"] = issues
    data.setdefault("accommodations", pd.DataFrame())
    data["intercity_transport"] = pd.concat(
        [data.pop("outbound", pd.DataFrame()), data.pop("return", pd.DataFrame())],
        ignore_index=True,
    )
    return data

# ═══════════════ 规划主流程 ═══════════════

#行程plan → 前端时间轴卡片要的精简JSON, 没有行程返回None
def plan_to_frontend(plan):
    if not plan.get("itinerary"):
        return None
    days = []
    for day in plan.get("itinerary", []):
        acts = []
        for act in day.get("activities", []):
            activity = {
                "type": act.get("type", ""),                  # train/airplane/intercity/breakfast/lunch/dinner/attraction/accommodation/free
                "position": act.get("position", ""),          # 地点(车站/餐厅/景点/酒店)
                "start": act.get("start", ""),                # 跨城交通: 出发城市
                "end": act.get("end", ""),                    # 跨城交通: 到达城市
                "vehicle": act.get("TrainID", "") or act.get("FlightID", ""),  # 车次/航班号
                "start_time": act.get("start_time", ""),
                "end_time": act.get("end_time", ""),
                "cost": round(float(act.get("cost", 0) or 0), 2),
                "transports": [                               # 市内交通(前往该活动的过程)
                    {"mode": ride.get("mode", ""), "start_time": ride.get("start_time", ""),
                     "end_time": ride.get("end_time", ""),
                     "cost": round(float(ride.get("cost", 0) or 0), 2)}
                    for ride in act.get("transports", [])
                ],
            }
            for field in ("source", "source_reason", "source_status", "queried_at"):
                if act.get(field):
                    activity[field] = act[field]
            if activity["type"] in ("train", "airplane", "intercity"):
                activity["transport_status"] = act.get("transport_status", "reference")
                if act.get("service_date"):
                    activity["service_date"] = act["service_date"]
            acts.append(activity)
        entry = {"day": day.get("day", 0), "activities": acts}
        if plan.get("departure_date"):
            entry["date"] = (plan["departure_date"] + timedelta(days=entry["day"] - 1)).isoformat()
        days.append(entry)
    # 总花费与规划器使用同一口径: 活动费用 + 各自交通费
    total_cost = activity_cost(act for day in days for act in day["activities"])
    return {
        "days": len(days),
        "people": plan.get("people_number", 1),
        "total_cost": round(total_cost, 2),
        "warning": plan.get("warning"),       # 如"预算不足"，可为 None
        "unmet_attractions": plan.get("unmet_attractions", []),
        "source_issues": plan.get("source_issues", []),
        "itinerary": days,
    }

class PlanningState(TypedDict, total=False):
    query: str
    previous: dict
    constraints: dict
    cons: dict
    data: dict
    plan: dict
    deadline: float


async def extract_constraints(state: PlanningState):
    from app.agent.travel.services.planning_revision import parse_revision
    from app.agent.travel.services.slot_filler import get_slot_filler

    report_progress("slots")
    with stage("planning_slots"):
        if "previous" not in state:
            return {"constraints": await get_slot_filler().fill_slots(state["query"])}
        try:
            revised = await parse_revision(state["previous"], state["query"])
            if revised == state["previous"]:
                raise ValueError("草稿条件没有变化。请说明要调整的内容。")
            return {"constraints": revised}
        except ValueError as error:
            return {"constraints": state["previous"], "plan": {
                "itinerary": [], "needs_input": True, "warning": str(error),
            }}


def validate_constraints(state: PlanningState):
    if "plan" in state:
        return {}
    cons = dict(state["constraints"])
    missing = [label for key, label in (
        ("start_city", "出发地"), ("target_city", "目的地"), ("days", "天数"),
        ("budget", "总预算"), ("people_number", "人数"),
    ) if cons.get(key) in (None, "?", "")]
    if missing:
        suffix = "，然后连同原来的旅行要求一起发送。" if "previous" not in state else "。"
        return {"plan": {"itinerary": [], "missing_fields": missing,
                "warning": "请补充或更正" + "、".join(missing) + suffix}}
    if cons["days"] > 7:
        return {"plan": {"itinerary": [], "missing_fields": ["天数"],
                "warning": "目前一次最多规划 7 天。请缩短天数或分段规划。"}}

    if cons.get("departure_date") is not None:
        try:
            departure = date.fromisoformat(cons["departure_date"])
            if departure.isoformat() != cons["departure_date"] or departure < datetime.now(CHINA_TIME).date():
                raise ValueError("invalid departure date")
            cons["return_date"] = departure + timedelta(days=cons["days"] - 1)
        except (TypeError, ValueError, OverflowError):
            return {"plan": {"itinerary": [], "missing_fields": ["出发日期"],
                    "warning": "请填写今天或之后的出发日期，格式为 YYYY-MM-DD。"}}
        cons["departure_date"] = departure
    return {"cons": cons}


async def fetch_planning_data(state: PlanningState):
    report_progress("data")
    with stage("planning_data"):
        remaining = state.get("deadline", time.monotonic() + REQUEST_LIMIT) - time.monotonic()
        async with asyncio.timeout(max(0, remaining)):
            return {"data": await load_data(state["cons"])}


async def search_itinerary(state: PlanningState):
    report_progress("search")
    cons, data = state["cons"], state["data"]
    started = time.perf_counter()
    deadline = min(state.get("deadline", float("inf")), time.monotonic() + planner_engine.TIME_LIMIT)
    source_issues = [
        {"source": SOURCE_LABELS[source], "reason": reason}
        for source, reason in data.get("source_issues", {}).items()
    ]

    def search():
        planner = Planner(cons, data, deadline=deadline, backtrack_limit=planner_engine.TOTAL_RETRY_CAP)
        missing = []
        if not planner.same_city:
            if not planner.rides_out:
                missing.append("outbound")
            if not planner.rides_back:
                missing.append("return")
        if planner.days > 1 and not planner.hotels:
            missing.append("accommodations")
        if missing:
            reported = {issue["source"] for issue in source_issues}
            source_issues.extend({"source": SOURCE_LABELS[key], "reason": "empty"}
                                 for key in missing if SOURCE_LABELS[key] not in reported)
            return False, {"failure_code": "planning_data_unavailable"}, 0, 0, None

        ok, result = planner.search()
        if not ok and (planner.stop or planner.day_limit_reached):
            result["failure_code"] = "planning_search_limit"
        if ok or planner.stop or not cons.get("required_attractions"):
            return ok, result, planner.nodes, planner.bt, None

        available = {str(row.get("name", "")) for row in data["attractions"].to_dict("records")}
        known_required = [name for name in cons["required_attractions"] if name in available]
        relaxed_cons = {**cons, "required_attractions": known_required}
        fallback = Planner(relaxed_cons, data, require_all_required=False, deadline=deadline,
                           backtrack_limit=planner_engine.TOTAL_RETRY_CAP - planner.bt)
        fallback_ok, fallback_result = fallback.search()
        if not fallback_ok:
            if fallback.stop or fallback.day_limit_reached:
                result["failure_code"] = "planning_search_limit"
            return False, result, planner.nodes + fallback.nodes, planner.bt + fallback.bt, None

        visited = {activity["position"] for day in fallback_result
                   for activity in day["activities"] if activity["type"] == "attraction"}
        missing_data = [name for name in cons["required_attractions"] if name not in available]
        not_scheduled = [name for name in known_required if name not in visited]
        reasons = []
        if missing_data:
            reasons.append("目的地数据中未找到：" + "、".join(missing_data))
        if not_scheduled:
            reasons.append("受天数、营业时间或预算限制未能安排：" + "、".join(not_scheduled))
        warning = (
            "已生成尽量满足要求的行程，但有必去景点未安排。" + "；".join(reasons)
        )
        return True, fallback_result, planner.nodes + fallback.nodes, planner.bt + fallback.bt, warning

    ok, result, nodes, backtracks, partial_warning = await asyncio.to_thread(search)
    logger.info("[solve] search_ms=%.1f nodes=%s backtracks=%s",
                (time.perf_counter() - started) * 1000, nodes, backtracks)
    if isinstance(result, list):
        plan = {"people_number": cons["people_number"], "start_city": cons["start_city"],
                "target_city": cons["target_city"], "itinerary": result,
                "departure_date": cons.get("departure_date")}
    else:
        plan = result
    if partial_warning:
        plan["warning"] = partial_warning
    plan["search_stats"] = {"nodes": nodes, "backtracks": backtracks}
    plan["source_issues"] = source_issues
    if not ok:
        if not plan.get("failure_code") and source_issues:
            plan["failure_code"] = "planning_data_unavailable"
        if plan.get("failure_code") == "planning_data_unavailable":
            plan["warning"] = "暂未取得规划所需的数据，请稍后重试。"
            if cons.get("departure_date") and any("铁路" in issue["source"] for issue in source_issues):
                plan["warning"] += f"请核对 {cons['departure_date']} 去程和 {cons['return_date']} 返程的预售日期。"
        elif plan.get("failure_code") == "planning_search_limit":
            plan["warning"] = "规划搜索达到时间或回溯上限。可以缩短天数或减少必去景点后再试。"
        return {"plan": plan}

    # 引擎已保证时间有序不重叠, 这里只兜底过滤深夜活动
    for day in plan.get("itinerary", []):
        day["activities"] = [act for act in day.get("activities", []) if sleep_ok(act)]

    # 预算警告
    activities = [act for day in plan.get("itinerary", []) for act in day.get("activities", [])]
    visited = {act["position"] for act in activities if act["type"] == "attraction"}
    if activity_cost(activities) > cons["budget"]:
        return {"plan": {"itinerary": [], "warning": "没有找到同时满足总预算和必去景点要求的行程。",
                         "source_issues": source_issues}}
    missing_required = set(cons.get("required_attractions", ())) - visited
    plan["unmet_attractions"] = sorted(missing_required)
    if missing_required and not plan.get("warning"):
        plan["warning"] = "已生成尽量满足要求的行程，但有必去景点未安排：" + "、".join(sorted(missing_required))
    return {"plan": plan}


_builder = StateGraph(PlanningState)
_builder.add_node("extract", extract_constraints)
_builder.add_node("validate", validate_constraints)
_builder.add_node("fetch", fetch_planning_data)
_builder.add_node("search", search_itinerary)
_builder.add_edge(START, "extract")
_builder.add_edge("extract", "validate")
_builder.add_conditional_edges("validate", lambda state: END if "plan" in state else "fetch", [END, "fetch"])
_builder.add_edge("fetch", "search")
_builder.add_edge("search", END)
planning_graph = _builder.compile()
