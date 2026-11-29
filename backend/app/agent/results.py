"""Machine-readable tool failures; user-facing prose is never used as control flow."""
import json
from app.agent.contracts import AgentResult, AgentStatus

RESULT_PREFIX = '__TOOL_RESULT__::'


def failure(code, message):
    return RESULT_PREFIX + json.dumps({'ok': False, 'code': code, 'message': message}, ensure_ascii=False)


def unpack(text):
    if isinstance(text, str) and text.startswith(RESULT_PREFIX):
        try:
            payload = json.loads(text[len(RESULT_PREFIX):])
        except ValueError:
            return None
        return payload if isinstance(payload, dict) else None
    return None


def result_to_text(result: AgentResult) -> str:
    """Serialize an internal result for LangChain tool boundaries."""
    return RESULT_PREFIX + json.dumps(result.as_dict(), ensure_ascii=False)


def text_to_result(text: str) -> AgentResult | None:
    payload = unpack(text)
    if not payload or "status" not in payload:
        return None
    try:
        return AgentResult(
            status=AgentStatus(payload["status"]),
            message=payload.get("message", ""),
            data=payload.get("data"),
            citations=payload.get("citations", []),
            side_effects=payload.get("side_effects", []),
            retryable=bool(payload.get("retryable", False)),
            code=payload.get("code"),
        )
    except (KeyError, TypeError, ValueError):
        return None
