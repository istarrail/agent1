"""Query RollingGo hotels over MCP Streamable HTTP."""

import asyncio
import json
import math
import os
from datetime import datetime, timezone

import httpx
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, TextContent

from app.agent.utils.logger_handler import logger


ROLLINGGO_URL = "https://mcp.rollinggo.cn/mcp"
HOTEL_TOOL = "searchHotels"
load_dotenv()


async def _find_hotel_tool(session: ClientSession) -> bool:
    cursor = None
    seen = set()
    while True:
        page = await session.list_tools(cursor=cursor)
        if any(tool.name == HOTEL_TOOL for tool in page.tools):
            return True
        cursor = page.nextCursor
        if not cursor or cursor in seen:
            return False
        seen.add(cursor)


def _hotel_rows(result: CallToolResult, city: str, max_price: float, limit: int) -> list[dict]:
    if result.isError:
        return []
    payloads = [result.structuredContent] if result.structuredContent is not None else []
    for block in result.content:
        if isinstance(block, TextContent):
            try:
                payloads.append(json.loads(block.text))
            except ValueError:
                continue
    for payload in payloads:
        hotels = payload.get("hotelInformationList") if isinstance(payload, dict) else None
        if not isinstance(hotels, list):
            continue
        rows = []
        for hotel in hotels:
            if not isinstance(hotel, dict):
                continue
            name = hotel.get("name")
            quote = hotel.get("price")
            try:
                price = float(quote["lowestPrice"]) if isinstance(quote, dict) else 0
                lat = float(hotel.get("latitude") or 0)
                lon = float(hotel.get("longitude") or 0)
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if (not isinstance(name, str) or not name.strip() or not 0 < price <= max_price
                    or not all(math.isfinite(value) for value in (price, lat, lon))):
                continue
            rows.append({"name": name.strip(), "city": city, "price": price,
                         "lat": lat, "lon": lon, "numbed": "双人床"})
            if len(rows) >= limit:
                break
        if rows:
            return rows
    return []


class RollingGoClient:
    def __init__(self):
        self.api_key = os.getenv("ROLLINGGO_KEY", "").strip()
        self._client = httpx.AsyncClient(
            timeout=15.0,
            headers={"Authorization": f"Bearer {self.api_key}"},
        )

    async def search_hotels(
        self, city: str, max_price: float = 9999, guests: int = 2, limit: int = 20
    ) -> list[dict]:
        if limit <= 0:
            return []
        if not self.api_key:
            logger.warning("[rollinggo] missing_api_key")
            return self._fallback(city, "unconfigured")
        try:
            async with asyncio.timeout(20):
                async with streamable_http_client(ROLLINGGO_URL, http_client=self._client) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        if not await _find_hotel_tool(session):
                            logger.warning("[rollinggo] search_hotels_tool_unavailable")
                            return self._fallback(city, "unavailable")
                        result = await session.call_tool(HOTEL_TOOL, arguments={
                            "place": city,
                            "placeType": "城市",
                            "originQuery": f"{city}酒店",
                            "filterOptions": {"maxPricePerNight": max_price},
                        })
                        hotels = _hotel_rows(result, city, max_price, limit)
                        if hotels:
                            queried_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
                            return [{**hotel, "source": "RollingGo", "queried_at": queried_at} for hotel in hotels]
                        logger.warning("[rollinggo] no_usable_hotels tool_error=%s", result.isError)
                        return self._fallback(city, "unavailable" if result.isError else "empty")
        except (TimeoutError, httpx.TimeoutException):
            logger.warning("[rollinggo] request_timeout")
            return self._fallback(city, "timeout")
        except Exception as error:
            logger.warning("[rollinggo] request_failed type=%s", type(error).__name__)
        return self._fallback(city, "unavailable")

    def _fallback(self, city: str, reason: str) -> list[dict]:
        return [{
            "name": f"{city}快捷酒店",
            "is_reference": True,
            "source": "reference",
            "source_reason": reason,
            "city": city,
            "price": 200,
            "lat": None,
            "lon": None,
            "numbed": "双人床",
        }]

    async def close(self):
        await self._client.aclose()


async def _test():
    client = RollingGoClient()
    try:
        hotels = await client.search_hotels("成都", max_price=500, limit=5)
        for hotel in hotels:
            label = "参考估价" if hotel.get("is_reference") else "RollingGo 报价"
            print(f"{hotel['name']} {hotel['price']} 元（{label}）")
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(_test())
