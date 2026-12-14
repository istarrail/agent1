"""Redis-backed travel data with read-only reference data from the repository."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import pandas as pd
from redis.exceptions import RedisError

from app.agent.travel.data_source.amap_client import AmapClient
from app.agent.travel.data_source.rollinggo_client import RollingGoClient
from app.agent.travel.data_source import transport_client
from app.agent.utils.logger_handler import logger
from app.config.cache_config import redis_client


DATA_DIR = Path(__file__).resolve().parents[3] / "data"
ATTRACTIONS_FILE = DATA_DIR / "attractions.json"
RESTAURANTS_FILE = DATA_DIR / "restaurants.json"
TRANSPORT_FILE = DATA_DIR / "transport.json"
CHINA_TIME = timezone(timedelta(hours=8))
POI_TTL = 24 * 60 * 60
HOTEL_TTL = 15 * 60
RAIL_CACHE_TTL = timedelta(minutes=30)
RAIL_REFERENCE_TTL = 7 * 24 * 60 * 60
BED_CAPACITY = {"双人床": 2, "大床房": 2, "单人床": 1, "家庭房": 4, "三人间": 3}


def _key(kind: str, *parts: str) -> str:
    return ":".join(("tracord", "travel", "v1", kind, *(quote(part, safe="") for part in parts)))


async def _cached_rows(key: str) -> list[dict]:
    try:
        async with asyncio.timeout(1):
            value = await redis_client.get(key)
        rows = json.loads(value) if value else []
    except (RedisError, TimeoutError, ValueError) as error:
        logger.warning("[travel_cache] read_failed type=%s", type(error).__name__)
        return []
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return []
    return rows


async def _save_rows(rows: list[dict], ttl: int, *keys: str) -> None:
    if not rows:
        return
    try:
        data = json.dumps(rows, ensure_ascii=False, allow_nan=False)
        async with asyncio.timeout(1):
            async with redis_client.pipeline(transaction=True) as pipe:
                for key in keys:
                    pipe.set(key, data, ex=ttl)
                await pipe.execute()
    except (RedisError, TimeoutError, ValueError, TypeError) as error:
        logger.warning("[travel_cache] write_failed type=%s", type(error).__name__)


@lru_cache(maxsize=3)
def _reference_rows(path: Path) -> list[dict]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    except (OSError, ValueError) as error:
        logger.warning("[travel_data] reference_unavailable file=%s type=%s", path.name, type(error).__name__)
        return []


async def _load_pois(city: str, kind: str, path: Path, cuisine: str | None = None) -> pd.DataFrame:
    key = _key(kind, city, cuisine or "")
    rows = await _cached_rows(key)
    if not rows:
        rows = [
            {**row, "source": "reference"} for row in await asyncio.to_thread(_reference_rows, path)
            if row.get("city") == city and (not cuisine or cuisine in (row.get("cuisine") or ""))
        ]
        if not rows:
            client = AmapClient()
            try:
                if kind == "attractions":
                    rows = await client.search_attractions(city)
                else:
                    rows = await client.search_restaurants(city, keyword=cuisine or f"{city}特色菜")
                queried_at = datetime.now(CHINA_TIME).isoformat(timespec="seconds")
                rows = [{**row, "source": "AMap", "queried_at": queried_at} for row in rows]
            finally:
                await client.close()
        await _save_rows(rows, POI_TTL, key)
    return pd.DataFrame(rows)


async def load_attractions(city: str) -> pd.DataFrame:
    return await _load_pois(city, "attractions", ATTRACTIONS_FILE)


async def load_restaurants(city: str, cuisine: str | None = None) -> pd.DataFrame:
    return await _load_pois(city, "restaurants", RESTAURANTS_FILE, cuisine)


async def load_hotels(city: str, max_price: float = 9999) -> pd.DataFrame:
    key = _key("hotels", city, str(float(max_price)))
    rows = await _cached_rows(key)
    if not rows:
        client = RollingGoClient()
        try:
            rows = await client.search_hotels(city, max_price=max_price)
        finally:
            await client.close()
        rows = [
            {**row, "numbed": BED_CAPACITY.get(str(row.get("numbed", "")), 2)}
            for row in rows
        ]
        await _save_rows([row for row in rows if not row.get("is_reference")], HOTEL_TTL, key)
    return pd.DataFrame(rows)


def _usable_rides(rows: list[dict]) -> list[dict]:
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
    now = datetime.now(CHINA_TIME)
    today = now.date()
    last_bookable = today + timedelta(days=14)
    requested = travel_date.isoformat() if travel_date else None
    query_date = requested or last_bookable.isoformat()
    in_window = travel_date is not None and today <= travel_date <= last_bookable
    route = f"{from_city}→{to_city}"
    dated_key = _key("rail", from_city, to_city, query_date)
    latest_key = _key("rail", from_city, to_city, "latest")
    dated = _usable_rides(await _cached_rows(dated_key)) if requested else []
    records = [
        row for row in dated if in_window and row.get("service_date") == requested
        and _recent_rail_quote(row, now)
    ]
    verified = bool(records)
    source_reason = None

    if not records:
        latest = _usable_rides(await _cached_rows(latest_key))
        if not latest and not dated:
            seed = _usable_rides([
                row for row in await asyncio.to_thread(_reference_rows, TRANSPORT_FILE)
                if row.get("_key") == route
            ])
            if seed:
                best = max(seed, key=lambda row: (
                    requested is not None and row.get("service_date") == requested,
                    row.get("queried_at") or "",
                ))
                latest = [row for row in seed if row.get("service_date") == best.get("service_date")]

        if in_window or (travel_date is None and not latest):
            df = await transport_client.search_trains(from_city, to_city, query_date)
            source_reason = df.attrs.get("source_reason")
            queried_at = datetime.now(CHINA_TIME).isoformat(timespec="seconds")
            records = [
                {**row, "source": "12306", "service_date": query_date, "queried_at": queried_at}
                for row in _usable_rides(df.to_dict("records"))
            ]
            if records:
                verified = in_window
                await _save_rows(records, RAIL_REFERENCE_TTL, dated_key, latest_key)
        if not records:
            records = dated or latest

    df = pd.DataFrame([
        {**row, "transport_status": "date_matched" if verified else "reference"}
        for row in records
    ])
    if source_reason:
        df.attrs["source_reason"] = source_reason
    for old_name, name in {"StartCity": "start_city", "EndCity": "end_city"}.items():
        if old_name in df:
            df[name] = df[old_name]
    train_id = "TrainID" if "TrainID" in df else "train_id"
    if train_id in df:
        df["transport_type"] = df[train_id].map(
            lambda number: "airplane" if str(number).startswith("FL") else "train"
        )
    return df
