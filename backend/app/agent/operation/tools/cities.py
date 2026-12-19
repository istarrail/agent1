from langchain_core.tools import tool
from app.services.cities import CitiesService
from app.agent.utils.logger_handler import logger
from app.core.constants import CITY_ADCODE_MAP, ADCODE_CITY_MAP
from app.agent.operation.schemas.cities import CityListInput
from fastapi import HTTPException
from app.agent.results import failure
from app.agent.contracts import AgentResult, AgentStatus, legacy_message

#城市操作工具
def city_tools(service: CitiesService, user_id: int):
    @tool(
            args_schema=CityListInput,
            return_direct=True,
            description="当用户想要点亮或记录自己曾经去过某个城市时使用。支持一次点亮多个城市，例如：去过北京、上海、广州。",
    )
    async def light_city(city_names: list[str]) -> str:
        if not city_names:                                     # 空列表防御: 没有要点的城市
            return "没有需要点亮的城市"
        try:
            # 逐个点亮, 收集成败; 部分失败也要如实上报, 不整体报错
            success, already, failed = [], [], []
            for city_name in city_names:
                adcode = CITY_ADCODE_MAP.get(city_name)
                if not adcode:
                    failed.append(city_name)
                    continue
                if await service.city_repo.is_lighted(user_id, adcode):   # 已点亮是正常状态, 不进异常流
                    already.append(city_name)
                    continue
                try:
                    await service.light_city(user_id=user_id, adcode=adcode)
                    success.append(city_name)
                except HTTPException as e:
                    failed.append(f"{city_name}({e.detail})")
                except Exception:
                    failed.append(city_name)
            parts = []
            if success: parts.append(f"点亮城市{'、'.join(success)}成功")
            if already: parts.append(f"{'、'.join(already)}之前已点亮过")
            if failed: parts.append(f"{'、'.join(failed)}点亮失败")
            status = AgentStatus.SUCCESS
            if failed:
                status = AgentStatus.PARTIAL if success or already else AgentStatus.TOOL_ERROR
            return legacy_message(AgentResult(
                status, "；".join(parts), data={"lit": success, "already_lit": already, "failed": failed},
                side_effects=[{"action": "light_city", "city": name} for name in success],
                code="city_error" if failed else None,
            ))
        except Exception as e:
            logger.warning("[cities] write_failed type=%s", type(e).__name__)
            return failure('city_error', '点亮城市失败')

    @tool(description="当用户想要查看自己曾经去过的城市时使用。")
    async def get_lighted_cities() -> str | list[str]:
        try:
            result = await service.get_lighted_cities(user_id=user_id)
            city_names = [ADCODE_CITY_MAP[adcode] for adcode in result if adcode in ADCODE_CITY_MAP]
            return city_names
        except Exception as e:
            logger.warning("[cities] query_failed type=%s", type(e).__name__)
            return failure('city_query_error', '查看自己曾经去过的城市失败')

    return [light_city, get_lighted_cities]
