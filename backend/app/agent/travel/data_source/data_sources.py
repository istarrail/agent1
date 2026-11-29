"""
数据源层: 本地 JSON 优先 → API 兜底 → 追加 JSON
用法:
    df = await load_attractions("成都")
    df = await load_restaurants("成都", "火锅")
"""
import json, asyncio
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import pandas as pd
from app.agent.travel.data_source.amap_client import AmapClient
from app.agent.utils.logger_handler import logger

DATA_DIR = Path(__file__).parent.parent.parent.parent / "data"
ATTRACTIONS_FILE = DATA_DIR / "attractions.json"
RESTAURANTS_FILE = DATA_DIR / "restaurants.json"
_lock = asyncio.Lock()


def _read_json(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, data: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _append_new(existing: list[dict], new_data: list[dict],
                max_per_city: int = 0) -> list[dict]:
    """追加新数据，超上限则跳过"""
    if max_per_city > 0:
        counts = Counter(d["city"] for d in existing)

    added = []
    for d in new_data:
        if max_per_city > 0 and counts.get(d["city"], 0) >= max_per_city:
            continue
        added.append(d)
        if max_per_city > 0:
            counts[d["city"]] += 1

    return existing + added


async def load_attractions(city: str) -> pd.DataFrame:
    """本地有→直接用 | 本地没有→高德→追加 JSON→返回"""
    async with _lock:
        all_data = _read_json(ATTRACTIONS_FILE)
        local = [d for d in all_data if d["city"] == city]

        if local:
            logger.info(f"[景点] {city}: 本地 {len(local)} 条")
            return pd.DataFrame(local)

        logger.info(f"[景点] {city}: 本地无, 调用高德...")
        client = AmapClient()
        try:
            new_data = await client.search_attractions(city)
        finally:
            await client.close()

        if not new_data:
            return pd.DataFrame()

        all_data = _append_new(all_data, new_data, max_per_city=70)
        _write_json(ATTRACTIONS_FILE, all_data)

        result = [d for d in all_data if d["city"] == city]
        logger.info(f"[景点] {city}: 新增 {len(result)} 条")
        return pd.DataFrame(result)


async def load_restaurants(city: str, cuisine: str = None) -> pd.DataFrame:
    """本地有→直接用 | 本地没有→高德→追加 JSON→返回"""
    async with _lock:
        all_data = _read_json(RESTAURANTS_FILE)
        local = [d for d in all_data if d["city"] == city]
        if cuisine:
            local = [d for d in local if cuisine in d.get("cuisine", "")]

        if local:
            logger.info(f"[餐厅] {city} {cuisine or ''}: 本地 {len(local)} 条")
            return pd.DataFrame(local)

        search_kw = cuisine or f"{city}特色菜"
        logger.info(f"[餐厅] {city} {search_kw}: 本地无, 调用高德...")
        client = AmapClient()
        try:
            new_data = await client.search_restaurants(city, keyword=search_kw)
        finally:
            await client.close()

        if not new_data:
            return pd.DataFrame()

        all_data = _append_new(all_data, new_data, max_per_city=100)
        _write_json(RESTAURANTS_FILE, all_data)

        result = [d for d in all_data if d["city"] == city]
        if cuisine:
            result = [d for d in result if cuisine in d.get("cuisine", "")]
        logger.info(f"[餐厅] {city} {search_kw}: 新增 {len(result)} 条")
        return pd.DataFrame(result)


async def load_hotels(city: str, max_price: float = 9999) -> pd.DataFrame:
    from app.agent.travel.data_source.rollinggo_client import RollingGoClient
    client = RollingGoClient()
    try:
        hotels = await client.search_hotels(city, max_price=max_price)
    finally:
        await client.close()
    if not hotels:
        return pd.DataFrame()
    BED_MAP = {"双人床": 2, "大床房": 2, "单人床": 1, "家庭房": 4, "三人间": 3}
    for h in hotels:
        h["numbed"] = BED_MAP.get(str(h.get("numbed", "")), 2)
    return pd.DataFrame(hotels)


TRANSPORT_FILE = DATA_DIR / "transport.json"
CHINA_TIME = timezone(timedelta(hours=8))
RAIL_CACHE_TTL = timedelta(minutes=30)


def _usable_rides(rows: list[dict]) -> list[dict]:
    # The planner uses a single-day timeline for each intercity leg.
    return [
        row for row in rows
        if isinstance(row.get("Cost"), (int, float)) and 0 < row["Cost"] < float("inf")
        and isinstance(row.get("BeginTime"), str) and isinstance(row.get("EndTime"), str)
        and row["BeginTime"] < row["EndTime"]
        and (not isinstance(row.get("Duration"), str) or row["Duration"] < "24:00")
    ]


def _recent_rail_quote(row: dict, now: datetime) -> bool:
    try:
        age = now - datetime.fromisoformat(row["queried_at"])
    except (KeyError, TypeError, ValueError):
        return False
    return timedelta(0) <= age <= RAIL_CACHE_TTL


async def load_transport(from_city: str, to_city: str, travel_date: date | None = None) -> pd.DataFrame:
    """Reuse fresh quotes for the requested date, otherwise label route history as reference."""
    key = f"{from_city}→{to_city}"
    now = datetime.now(CHINA_TIME)
    today = now.date()
    last_bookable = today + timedelta(days=14)
    requested = travel_date.isoformat() if travel_date else None
    async with _lock:
        route = _usable_rides([row for row in _read_json(TRANSPORT_FILE) if row.get("_key") == key])

    in_window = travel_date is not None and today <= travel_date <= last_bookable
    records = [row for row in route if in_window and row.get("service_date") == requested
               and _recent_rail_quote(row, now)]
    verified = bool(records)
    if not records and (in_window or (travel_date is None and not route)):
        from app.agent.travel.data_source.transport_client import search_trains

        query_date = requested or last_bookable.isoformat()
        df = await search_trains(from_city, to_city, query_date)
        queried_at = datetime.now(CHINA_TIME).isoformat(timespec="seconds")
        records = [
            {**row, "_key": key, "service_date": query_date, "queried_at": queried_at}
            for row in _usable_rides(df.to_dict("records"))
        ]
        if records:
            verified = in_window
            async with _lock:
                cache = [row for row in _read_json(TRANSPORT_FILE)
                         if (row.get("_key"), row.get("service_date")) != (key, query_date)]
                _write_json(TRANSPORT_FILE, cache + records)

    if not records and route:
        latest = max(route, key=lambda row: (
            row.get("service_date") == requested and requested is not None, row.get("queried_at") or ""
        ))
        records = [row for row in route if row.get("service_date") == latest.get("service_date")]

    df = pd.DataFrame([
        {**row, "transport_status": "date_matched" if verified else "reference"}
        for row in records
    ])
    for old_name, name in {"StartCity": "start_city", "EndCity": "end_city"}.items():
        if old_name in df:
            df[name] = df[old_name]
    train_id = "TrainID" if "TrainID" in df else "train_id"
    if train_id in df:
        df["transport_type"] = df[train_id].map(
            lambda number: "airplane" if str(number).startswith("FL") else "train"
        )
    return df
