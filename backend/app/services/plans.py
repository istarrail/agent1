from decimal import Decimal
import re

from app.core.constants import ADCODE_CITY_MAP, CATEGORY_ENUM_MAP
from app.crud.budget import BudgetRepository
from app.crud.plans import PlanRepository
from app.schemas.agent import CHAT_QUERY_MAX_LENGTH
from app.schemas.plans import PlanningDraftOut
from fastapi import HTTPException


class PlanService:
    def __init__(self, repo: PlanRepository):
        self.repo = repo    # plans表的数据库操作

    #新增或更新计划
    async def set_plan(self, user_id: int, adcode: str, content: str):
        return await self.repo.set_plan(user_id=user_id, adcode=adcode, content=content)

    #获取某城市计划
    async def get_plan(self, user_id: int, adcode: str):
        return await self.repo.get_plan(user_id, adcode)

    #获取用户所有计划
    async def get_plans(self, user_id: int):
        return await self.repo.get_plans(user_id)

    async def build_planning_draft(
        self, user_id: int, adcode: str, budget_repo: BudgetRepository
    ) -> PlanningDraftOut:
        city = ADCODE_CITY_MAP.get(adcode)
        if not city:
            raise HTTPException(status_code=422, detail="请选择支持规划的目的地城市")

        plan = await self.get_plan(user_id, adcode)
        budgets = await budget_repo.get_budgets(user_id, adcode)
        content = plan.content.strip() if plan else ""
        if not content and not budgets:
            raise HTTPException(status_code=404, detail="请先保存这座城市的计划或预算")

        lines = [f"请帮我规划去{city}的旅行行程。", f"目的地：{city}"]
        if budgets:
            total = sum((item.amount for item in budgets), Decimal("0.00"))
            lines.append(f"总预算：{total:.2f} 元")
            details = []
            for item in sorted(budgets, key=lambda item: (item.category, item.id)):
                label = CATEGORY_ENUM_MAP.get(item.category, "其他")
                if item.category == 6 and item.custom_category:
                    label = " ".join(item.custom_category.split()) or label
                details.append(f"{label} {item.amount:.2f} 元")
            lines.append("分类预算参考：" + "、".join(details))
        else:
            lines.append("总预算：未设置")
        prefix = "\n".join([*lines, "已有计划：", ""])
        content = content or "未填写"
        # The Web composer counts UTF-16 code units. Preserve the budget and
        # destination, and shorten only the notes if the draft would not fit.
        available = CHAT_QUERY_MAX_LENGTH * 2 - len(prefix.encode("utf-16-le"))
        encoded = content.encode("utf-16-le")
        truncated = len(encoded) > available
        if truncated:
            protected = []
            notes = []
            for line in content.splitlines():
                if re.match(r"^\s*(出发地|出发日期|天数|人数|必去景点)\s*[：:]", line):
                    protected.append(line.strip())
                else:
                    notes.append(line)
            if protected:
                fields = "\n".join(protected) + "\n"
                available -= len(fields.encode("utf-16-le"))
                if available < 2:
                    raise HTTPException(status_code=422, detail="规划要求过长，请缩短必去景点等字段后重试")
                prefix += fields
                encoded = "\n".join(notes).encode("utf-16-le")
            content = encoded[:available - 2].decode("utf-16-le", errors="ignore").rstrip() + "…"
        return PlanningDraftOut(query=prefix + content, truncated=truncated)

    #删除计划
    async def delete_plan(self, user_id: int, plan_id: int):
        result = await self.repo.delete_plan(user_id, plan_id)
        if not result:
            raise HTTPException(status_code=400, detail="计划不存在")
        return result
