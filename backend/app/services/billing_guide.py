"""Check that a recommendation attached to a bill quotes a matching city guide."""

import re

from app.agent.contracts import AgentResult, AgentStatus
from app.agent.travel.services.document_ids import document_id
from app.agent.utils.logger_handler import logger


async def verified_guide(city: str, topic: str, *, retrieve) -> AgentResult:
    food = topic in {"早茶美食", "早茶", "美食", "小吃"}
    subject = "景点" if not food else topic
    try:
        result = await retrieve(f"推荐{city}的{subject}")
        for citation in result.citations or []:
            if not isinstance(citation, dict) or not all(
                isinstance(citation.get(key), str) and citation[key].strip()
                for key in ("source", "doc_id", "chunk_id", "title", "quote")
            ):
                continue
            quote = citation.get("quote", "")
            source = citation.get("source")
            title = citation.get("title", "")
            if (
                result.status is AgentStatus.SUCCESS
                and quote
                and quote == result.message
                and source
                and citation.get("doc_id") == document_id(source, city)
                and citation.get("chunk_id", "").startswith(citation["doc_id"] + "-")
                and title.startswith(city)
                and food == ("美食" in title)
                and ("早茶" not in topic or re.search("虾饺|肠粉|烧卖|叉烧包", quote))
            ):
                if "早茶" in topic:
                    dish = re.search("虾饺|肠粉|烧卖|叉烧包", quote).group()
                    message = f"在{city}喝早茶可以试试{dish}。\n攻略原文：{quote}"
                elif not food and (places := re.match(r"（[^：]+主要景点：([^、）]+)", quote)):
                    message = f"在{city}可以去{places[1]}。\n攻略原文：{quote}"
                else:
                    message = f"{city}推荐：{quote}"
                return AgentResult(AgentStatus.SUCCESS, message, citations=[citation])
    except Exception as error:
        logger.warning("[billing] guide_failed type=%s", type(error).__name__)
        return AgentResult(
            AgentStatus.TOOL_ERROR, "攻略服务暂时不可用，请单独重试推荐。", code="guide_failed"
        )
    return AgentResult(
        AgentStatus.NO_SOLUTION, f"未找到可核实的{city}{topic}资料。", code="insufficient_evidence"
    )
