"""Apply explicit edits to an existing plan without guessing omitted slots."""

import asyncio
import json
import re

from app.agent.travel.services.slot_filler import SlotFillerService, _call_llm, explicit_requirements


FIELDS = {
    "出发地": "start_city", "目的地": "target_city", "天数": "days",
    "总预算": "budget", "人数": "people_number", "出发日期": "departure_date",
    "必去景点": "required_attractions",
}
REQUIRED = ("start_city", "target_city", "days", "budget", "people_number")
LABELS = {field: label for label, field in FIELDS.items()}
EDIT_HINT = "请只写要修改的条件，例如「预算改成 2500」「人数：2」或「第二天不去灵隐寺了」。"
SMALL_COUNTS = dict(zip("一二两三四五六七八九十", (1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10)))
EDIT_CUE = re.compile(
    r"预算|上限|人数|天数|出发地|目的地|出发日期|必去景点|"
    r"^(?:改成|换成|改去|换去|不想去|不去|取消游览|加上|加一个|加个|增加景点)|"
    r"第[0-9一二三四五六七]+[天日].*(?:不去|不想去|取消游览)|"
    r"(?:[0-9]+|[一二两三四五六七八九十])\s*(?:个人|人|位|天|日)\s*(?:出发|同行|一起|[。！!]?$)"
)


def looks_like_revision(query: str) -> bool:
    text = query.strip()
    return bool(EDIT_CUE.search(text) or re.fullmatch(r"[0-9,.]+\s*元?[。！!]?", text))


def _count_text(value: str) -> str:
    value = re.sub(r"^([一二两三四五六七八九十])(?=\s*(?:个人|人|位|天|日|$))",
                   lambda match: str(SMALL_COUNTS[match[1]]), value)
    return value.removesuffix("个人")


class UnrecognizedEdit(ValueError):
    pass


def _add_attraction(updated: dict, name: str) -> None:
    updated["required_attractions"] = list(dict.fromkeys([*updated.get("required_attractions", ()), name]))
    exclusions = updated.get("excluded_attractions_by_day", {})
    if name in exclusions.get("all", ()):
        updated["excluded_attractions_by_day"] = {
            **exclusions, "all": [place for place in exclusions["all"] if place != name],
        }


def revise_constraints(previous: dict, query: str) -> dict:
    updated = dict(previous)
    missing = [key for key in REQUIRED if previous.get(key) in (None, "?", "")]
    for raw in re.split(r"[\n；;]", query):
        part = raw.strip().rstrip("。！!")
        if not part:
            continue
        fields = explicit_requirements(part)
        if not fields:
            change = re.fullmatch(r"(?:把)?(总预算|预算|人数|天数|出发日期|出发地|目的地)\s*(?:改为|改成|改到|是|为|[:：]|\s+)\s*(.+)", part)
            destination = re.fullmatch(r"(?:改成|换成|改去|换去)\s*去?\s*([\w ]{1,24})", part)
            if change:
                label, value = change.groups()
                fields = {"总预算" if label == "预算" else label: value}
            elif destination:
                fields = {"目的地": destination[1]}
            elif len(missing) == 1:
                label = LABELS[missing[0]]
                if label in ("人数", "天数", "总预算") and re.fullmatch(r"[\d,.]+\s*(?:个人|人|位|天|日|元)?", part):
                    fields = {label: part}
        if fields:
            if "人数" in fields:
                fields["人数"] = _count_text(fields["人数"])
            if "天数" in fields:
                fields["天数"] = _count_text(fields["天数"])
            if "出发日期" in fields and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", fields["出发日期"]):
                raise ValueError("请按 YYYY-MM-DD 填写出发日期。")
            parsed = SlotFillerService()._parse("", query="\n".join(f"{key}：{value}" for key, value in fields.items()))
            for label in fields:
                key = FIELDS[label]
                if parsed[key] in (None, "?", ""):
                    raise ValueError(f"请检查{label}的格式。")
                if key == "target_city" and parsed[key] != updated.get(key):
                    updated["required_attractions"] = []
                    updated.pop("excluded_attractions_by_day", None)
                updated[key] = parsed[key]
            continue

        addition = re.fullmatch(r"(?:加上|加一个|加个|增加景点|把)\s*([^，。；、：:]{1,40}?)(?:也加上)?", part)
        if addition and (not part.startswith("把") or part.endswith("也加上")):
            name = addition[1].strip(" \t《》")
            if not name or name in {"无", "?"}:
                raise ValueError(EDIT_HINT)
            _add_attraction(updated, name)
            continue
        removal = re.fullmatch(r"(?:第([1-7一二三四五六七])天)?(?:不想去|不去|取消游览)\s*([^，。；、：:]{1,40}?)\s*(?:了)?", part)
        if removal:
            day, name = removal.groups()
            name = name.strip(" \t《》")
            if not name or name in {"无", "?"}:
                raise ValueError(EDIT_HINT)
            day = str("一二三四五六七".index(day) + 1) if day and day in "一二三四五六七" else day
            exclusions = dict(updated.get("excluded_attractions_by_day", {}))
            key = day or "all"
            exclusions[key] = list(dict.fromkeys([*exclusions.get(key, ()), name]))
            updated["excluded_attractions_by_day"] = exclusions
            if day is None:
                updated["required_attractions"] = [place for place in updated.get("required_attractions", ()) if place != name]
            continue
        raise UnrecognizedEdit(EDIT_HINT)
    updated["overall_budget"] = updated.get("budget")
    return updated


async def parse_revision(previous: dict, query: str) -> dict:
    try:
        return revise_constraints(previous, query)
    except UnrecognizedEdit:
        pass

    fields = "、".join(FIELDS)
    prompt = (
        "把用户明确要求的旅行草稿修改转成 JSON 对象。"
        f"键只允许 {fields}、添加景点、删除景点。"
        "每个值必须是用户消息中连续出现的原文字符串。"
        "预算填金额，人数填人数，目的地填城市，添加景点和删除景点各填一个景点名称。"
        "有按天增删、条件句、非旅行修改或不确定时输出空对象。"
        "只输出 JSON。示例：两个人出发 → {\"人数\":\"两个人\"}，"
        "把 2500 元作为总花费上限 → {\"总预算\":\"2500 元\"}。"
        f"\n用户消息 JSON：{json.dumps(query, ensure_ascii=False)}\n输出："
    )
    try:
        async with asyncio.timeout(12):
            raw = await _call_llm(prompt)
        changes = json.loads(raw.strip().removeprefix("```json").removesuffix("```").strip())
    except (TimeoutError, ValueError):
        raise ValueError(EDIT_HINT) from None
    if not isinstance(changes, dict) or not changes or changes.keys() - (FIELDS.keys() | {"添加景点", "删除景点"}):
        raise ValueError(EDIT_HINT)
    if any(
        not isinstance(value, str) or not value.strip() or len(value) > 100 or value not in query
        or re.search(r"[\n；;：:]", value)
        for value in changes.values()
    ):
        raise ValueError(EDIT_HINT)

    lines = [f"{label}：{changes[label].strip()}" for label in FIELDS if label in changes]
    for label, prefix in (("添加景点", "加上"), ("删除景点", "不去")):
        if label in changes:
            # Day-specific exclusions must retain their day and use the deterministic parser.
            if re.search(r"第[0-9一二三四五六七]+[天日]", query):
                raise ValueError(EDIT_HINT)
            lines.append(prefix + changes[label].strip())
    return revise_constraints(previous, "\n".join(lines))
