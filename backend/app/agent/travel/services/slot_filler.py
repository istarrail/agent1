"""
槽位填充服务: 从 RAG 检索相似示例, 喂给模型填出旅行约束
"""

import os, re, httpx
import asyncio
import json
from decimal import Decimal, InvalidOperation
from app.agent.travel.services.vector_store import VectorStoreService
from app.core.constants import CITY_ADCODE_MAP
from app.agent.utils.logger_handler import logger
from langchain_core.documents import Document

LLM_BASE  = os.environ.get("LLM_API_BASE", "http://127.0.0.1:8080/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen")


def _int(s, d):
    try: return int("".join(c for c in s if c.isdigit()))
    except Exception: return d


def _norm_city(city):
    """城市名不在映射表里就打回?"""
    city = city if city in CITY_ADCODE_MAP else city.removesuffix("市")
    return city if city in CITY_ADCODE_MAP else "?"


FIELD_NAMES = {
    "start_city": ("出发", "出发地", "起点", "始发", "from", "start_city"),
    "target_city": ("目的", "目的地", "终点", "目的城市", "目标", "to", "target_city"),
    "days": ("天数", "时长", "时间", "天", "days"),
    "budget": ("总预算", "预算", "费用", "花费", "budget", "overall_budget"),
    "people_number": ("人数", "人员", "people", "people_number"),
}
ALIASES = {label: field for field, labels in FIELD_NAMES.items() for label in labels}
EXPLICIT_LABELS = {"出发地", "目的地", "天数", "总预算", "人数", "必去景点", "出发日期"}


def explicit_requirements(query: str) -> dict:
    result = {}
    for part in re.split(r"[\n；;]", query):
        label, _, value = part.strip().replace("：", ":", 1).partition(":")
        if label.strip() in EXPLICIT_LABELS:
            result.setdefault(label.strip(), value.strip().rstrip("。"))
    return result


def _fields(raw: str) -> dict:
    raw = (raw or "").strip().removeprefix("```json").removesuffix("```").strip()
    if raw.startswith("{"):
        try:
            values = json.loads(raw)
        except ValueError:
            return {}
        return {ALIASES[k]: str(v) for k, v in values.items()
                if k in ALIASES and type(v) in (str, int, float)} if isinstance(values, dict) else {}
    labels = "|".join(sorted(ALIASES, key=len, reverse=True))
    parts = re.split(rf"(?:^|[\n、，,；;])\s*({labels})\s*[:：]", raw)
    return {ALIASES[k]: value.strip().strip("<>") for k, value in zip(parts[1::2], parts[2::2])}


def _budget(value):
    # Decimal prevents e.g. "1500.20 元" from being read as 150020.
    if not value or not re.fullmatch(r"\s*[¥￥]?\s*(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?\s*元?\s*", value):
        return None
    try:
        amount = Decimal(re.sub(r"[¥￥,元\s]", "", value))
    except InvalidOperation:
        return None
    return float(amount) if 0 < amount <= Decimal("99999999.99") else None


def _positive_count(value, units):
    match = re.fullmatch(rf"([0-9]{{1,4}})\s*(?:{units})?", value or "")
    return int(match[1]) if match and int(match[1]) > 0 else None


async def _call_llm(prompt):
    """异步调 LLM，先试 /completions 再试 /chat/completions，避免阻塞事件循环"""
    # trust_env=False: 绕过系统代理(Windows 代理会劫持 127.0.0.1 → 502), 直接连本地模型
    async with httpx.AsyncClient(base_url=LLM_BASE, timeout=60.0, trust_env=False) as client:
        for ep, payload in [
            ("/completions", {
                "model": LLM_MODEL, "temperature": 0.1, "max_tokens": 2000, "prompt": prompt,
                "stop": ["\n\n", "需求:"],
            }),
            ("/chat/completions", {
                "model": LLM_MODEL, "temperature": 0.1, "max_tokens": 2000,
                "messages": [{"role": "user", "content": prompt}],
                "stop": ["\n\n", "需求:"],
            }),
        ]:
            try:
                r = await client.post(ep, json=payload)
                data = r.json()
                if ep == "/completions":
                    text = data["choices"][0]["text"].strip()
                    text = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL).strip()
                    if text: return text
                else:
                    m = data["choices"][0]["message"]
                    c = m.get("content", "") or ""
                    rc = m.get("reasoning_content", "") or ""
                    ret = (c or rc).strip()
                    if ret: return ret
            except Exception: continue
    return ""


class SlotFillerService:
    def __init__(self):
        self.retriever = None

    #检索相似示例
    def retrieve_examples(self, query: str) -> list[Document]:
        if self.retriever is None:
            self.retriever = VectorStoreService().get_slot_retriever()
        return self.retriever.invoke(query)

    #拼提示词: 槽位说明 + 检索到的示例 + 当前query
    def _build_prompt(self, query: str, docs: list[Document], *, structured=False) -> str:
        instructions = '提取旅行需求，每行严格输出一个字段: 出发:城市、目的:城市、天数:整数、预算:整数、人数:整数。未知填?，不要输出解释或JSON。'
        if structured:
            instructions = ('只提取用户明确提供的信息，缺少字段填 null，不要猜测。'
                            '只输出 JSON，键为 start_city、target_city、days、budget、people_number。'
                            '预算使用总额（元），不得用分类预算代替。')
        lines = [instructions, "", "示例"]
        for doc in docs:
            slots = doc.metadata["slots"].replace(" ", "\n")
            if structured:
                slots = json.dumps(_fields(slots), ensure_ascii=False)
            lines += [f"需求: {doc.page_content}", "输出:", slots, ""]
        lines += [f"需求: {query}", "输出:"]
        return "\n".join(lines)

    #解析模型输出 → 约束dict
    def _parse(self, raw: str, *, query: str | None = None) -> dict:
        values = _fields(raw)
        explicit = explicit_requirements(query) if query is not None else {}
        values.update({ALIASES[k]: v for k, v in explicit.items() if k in ALIASES})
        c = {"start_city": values.get("start_city", "?"), "target_city": values.get("target_city", "?")}
        for field, unit, default in (("days", "天|日", 1), ("people_number", "人|位", 1)):
            value = values.get(field)
            c[field] = _positive_count(value, unit) if query is not None else max(1, _int(value or "", default))
        c["budget"] = _budget(values.get("budget"))
        if query is None and c["budget"] is None:
            c["budget"] = 5000
        em = {"beijing": "北京", "shanghai": "上海", "guangzhou": "广州", "shenzhen": "深圳",
              "chengdu": "成都", "chongqing": "重庆", "hangzhou": "杭州", "nanjing": "南京",
              "wuhan": "武汉", "suzhou": "苏州"}
        c["start_city"] = em.get(c["start_city"].lower(), c["start_city"])
        c["target_city"] = em.get(c["target_city"].lower(), c["target_city"])
        # 城市名不在映射表里就打回?
        c["start_city"] = _norm_city(c["start_city"])
        c["target_city"] = _norm_city(c["target_city"])
        c["overall_budget"] = c["budget"]
        if query is not None:
            date_match = re.search(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)", query)
            c["departure_date"] = explicit.get("出发日期", date_match[0] if date_match else None)
            c["required_attractions"] = list(dict.fromkeys(
                name.strip(" \t《》") for name in re.split(r"[、，,]", explicit.get("必去景点", ""))
                if name.strip(" \t《》") and name.strip() not in {"?", "无", "未设置"}
            ))
        return c

    #填槽
    async def fill_slots(self, query: str) -> dict:
        explicit = self._parse("", query=query)
        if all(explicit[key] not in (None, "?") for key in ("start_city", "target_city", "days", "budget", "people_number")):
            return explicit
        try:
            docs = await asyncio.to_thread(self.retrieve_examples, query)
        except Exception:
            logger.warning("[slots] example retrieval failed; continuing without examples", exc_info=True)
            docs = []
        prompt = self._build_prompt(query, docs, structured=True)
        raw = await _call_llm(prompt)
        return self._parse(raw, query=query)


# 单例：VectorStoreService 初始化会建 Chroma 连接，复用避免每次请求重建
_slot_filler: SlotFillerService | None = None

def get_slot_filler() -> SlotFillerService:
    global _slot_filler
    if _slot_filler is None:
        _slot_filler = SlotFillerService()
    return _slot_filler
