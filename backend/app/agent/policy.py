"""Authorization and side-effect policy shared by business workflows."""
from app.agent.contracts import AgentResult, AgentStatus


class ToolPolicy:
    @staticmethod
    def validate_user(user_id: int) -> AgentResult | None:
        if not isinstance(user_id, int) or user_id <= 0:
            return AgentResult(
                status=AgentStatus.AUTHORIZATION_ERROR,
                message="用户身份无效，无法执行此操作。",
                retryable=False,
                code="invalid_user",
            )
        return None

    @classmethod
    def require_user(cls, user_id: int) -> None:
        result = cls.validate_user(user_id)
        if result:
            raise PermissionError(result.code)
