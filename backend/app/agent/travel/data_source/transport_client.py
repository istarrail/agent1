"""
12306 火车票查询 — 直接调 12306 内部接口，零外部依赖
参考: mcp-server-12306 (drfccv)
用法: df = await search_trains("北京", "上海", "2026-08-15")
"""
import asyncio
import re
import pandas as pd
import httpx
from app.agent.utils.logger_handler import logger

# 12306 API endpoints
INIT_URL = "https://kyfw.12306.cn/otn/leftTicket/init"
TICKET_URL = "https://kyfw.12306.cn/otn/leftTicket/queryI"
PRICE_URL = "https://kyfw.12306.cn/otn/leftTicketPrice/queryAllPublicPrice"
STATION_JS = "https://kyfw.12306.cn/otn/resources/js/framework/station_name.js"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/123.0.0.0 Safari/537.36",
    "Referer": "https://kyfw.12306.cn/otn/leftTicket/init",
    "Origin": "https://kyfw.12306.cn",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "X-Requested-With": "XMLHttpRequest",
}

_station_map: dict[str, str] | None = None
_client: httpx.AsyncClient | None = None
_station_lock = asyncio.Lock()
_requests = asyncio.Semaphore(2)


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(15, connect=5),
            limits=httpx.Limits(max_connections=2, max_keepalive_connections=2),
            follow_redirects=True, headers=HEADERS,
        )
    return _client


async def close_transport_client() -> None:
    global _client
    client, _client = _client, None
    if client is not None:
        await client.aclose()


async def _get(url: str, *, params: dict | None = None) -> httpx.Response:
    client = _get_client()
    async with _requests:
        for attempt in range(2):
            try:
                response = await client.get(url, params=params)
                response.raise_for_status()
                return response
            except (httpx.TimeoutException, httpx.NetworkError, httpx.HTTPStatusError) as error:
                delay = 0.5
                if isinstance(error, httpx.HTTPStatusError):
                    if error.response.status_code not in (429, 502, 503, 504):
                        raise
                    retry_after = error.response.headers.get("Retry-After")
                    if retry_after:
                        # Respect longer server-directed pauses by skipping the retry.
                        if not retry_after.isascii() or not retry_after.isdecimal() or len(retry_after) > 2:
                            raise
                        delay = max(delay, int(retry_after))
                if attempt or delay > 3:
                    raise
                await asyncio.sleep(delay)


def _format_price(raw: str) -> float:
    """12306 价格: 原始值÷10=元 (如 01445→144.5)"""
    if not raw or not raw.strip():
        return 0.0
    try:
        return int(raw.strip()) / 10.0
    except ValueError:
        return 0.0


async def _load_stations() -> dict[str, str]:
    global _station_map
    if _station_map:
        return _station_map
    async with _station_lock:
        if _station_map:
            return _station_map
        try:
            response = await _get(STATION_JS)
        except httpx.HTTPError as error:
            logger.warning("[12306] station_lookup_failed type=%s", type(error).__name__)
            raise
        match = re.search(r"station_names\s*=\s*'([^']+)'", response.text)
        if not match:
            return {}
        stations = {}
        for item in match[1].split("@"):
            parts = item.split("|")
            if len(parts) >= 3:
                stations.setdefault(parts[1], parts[2])
        _station_map = stations
        return stations


async def search_trains(from_city: str, to_city: str, date: str) -> pd.DataFrame:
    try:
        stations = await _load_stations()
    except httpx.HTTPError as error:
        return _failed_query(error)
    from_code = stations.get(from_city, "")
    to_code = stations.get(to_city, "")
    if not from_code:
        for k, v in stations.items():
            if from_city in k: from_code = v; break
    if not to_code:
        for k, v in stations.items():
            if to_city in k: to_code = v; break
    if not from_code or not to_code:
        logger.warning(f"[12306] 车站未找到: {from_city}→{to_city}")
        return pd.DataFrame()

    try:
        params = {
            "leftTicketDTO.train_date": date,
            "leftTicketDTO.from_station": from_code,
            "leftTicketDTO.to_station": to_code,
            "purpose_codes": "ADULT",
        }
        await _get(INIT_URL)
        response = await _get(TICKET_URL, params=params)
        data = response.json().get("data") or {}
        tickets = data.get("result") or []
        if not tickets:
            return pd.DataFrame()
        station_map = data.get("map") or {}
        price_response = await _get(PRICE_URL, params=params)
        price_data = price_response.json()
        price_map = {}
        for item in price_data.get("data") or []:
            dto = item.get("queryLeftNewDTO", {})
            tn = dto.get("train_no", "")
            prices = [
                _format_price(dto.get(k, ""))
                for k in ("ze_price", "zy_price", "swz_price", "yz_price", "yw_price", "rw_price")
            ]
            valid = [p for p in prices if p > 0]
            if valid and tn:
                price_map[tn] = min(valid)

        # 4. 解析
        rows = []
        for item in tickets:
            parts = item.split("|")
            if len(parts) < 11: continue
            tn = parts[2]
            cost = price_map.get(tn, 0.0)
            # 公开车次号与查价使用的内部 train_no 是两个字段。
            train_code = parts[3]
            rows.append({
                "From": station_map.get(parts[6], parts[6]),
                "To": station_map.get(parts[7], parts[7]),
                "BeginTime": parts[8],
                "EndTime": parts[9],
                "Duration": parts[10],
                "Cost": cost,
                "TrainID": train_code,
                "StartCity": from_city,
                "EndCity": to_city,
            })

        logger.info(f"[12306] {from_city}→{to_city} {date}: {len(rows)}趟")
        return pd.DataFrame(rows)

    except Exception as e:
        logger.warning("[12306] query_failed type=%s", type(e).__name__)
        return _failed_query(e)


def _failed_query(error):
    frame = pd.DataFrame()
    frame.attrs["source_reason"] = "timeout" if isinstance(error, (TimeoutError, httpx.TimeoutException)) else "unavailable"
    return frame
