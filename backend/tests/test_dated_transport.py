from datetime import datetime, timedelta
import json

import httpx
import pandas as pd
import pytest
from redis.exceptions import ConnectionError

from app.agent.travel.data_source import data_sources, transport_client


@pytest.fixture
def cache(monkeypatch):
    class Cache:
        def __init__(self):
            self.values = {}
            self.ttls = {}

        async def get(self, key):
            return self.values.get(key)

        def pipeline(self, *, transaction):
            assert transaction
            return Pipeline(self)

    class Pipeline:
        def __init__(self, cache):
            self.cache = cache
            self.pending = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def set(self, key, value, *, ex):
            self.pending.append((key, value, ex))

        async def execute(self):
            for key, value, ttl in self.pending:
                self.cache.values[key] = value
                self.cache.ttls[key] = ttl

    cache = Cache()
    monkeypatch.setattr(data_sources, "redis_client", cache)
    return cache


async def test_rail_quotes_are_reused_by_date_and_old_data_is_reference(tmp_path, monkeypatch, cache):
    now = datetime.now(data_sources.CHINA_TIME)
    first = now.date() + timedelta(days=1)
    second = first + timedelta(days=1)
    outside = now.date() + timedelta(days=30)
    calls = []
    available = True
    row = {"StartCity": "北京", "EndCity": "杭州", "BeginTime": "08:00",
           "EndTime": "10:00", "Cost": 100, "TrainID": "G101"}

    async def train(start, end, query_date):
        calls.append((start, end, query_date))
        return pd.DataFrame([row, {**row, "TrainID": "G102", "Cost": 0}]) if available else pd.DataFrame()

    reference = tmp_path / "rail.json"
    original = json.dumps([{**row, "_key": "北京→杭州"}])
    reference.write_text(original, encoding="utf-8")
    monkeypatch.setattr(data_sources, "TRANSPORT_FILE", reference)
    monkeypatch.setattr(transport_client, "search_trains", train)

    for wanted in (first, first, second):
        quotes = await data_sources.load_transport("北京", "杭州", wanted)
        assert quotes["service_date"].tolist() == [wanted.isoformat()]
        assert quotes["transport_status"].tolist() == ["date_matched"]
        assert quotes["Cost"].tolist() == [100]
    assert [call[2] for call in calls] == [first.isoformat(), second.isoformat()]
    for wanted in (outside, None):
        quotes = await data_sources.load_transport("北京", "杭州", wanted)
        assert quotes["transport_status"].tolist() == ["reference"]
    assert len(calls) == 2

    key = data_sources._key("rail", "北京", "杭州", first.isoformat())
    assert cache.ttls[key] == data_sources.RAIL_REFERENCE_TTL
    records = json.loads(cache.values[key])
    for record in records:
        record["queried_at"] = (now - data_sources.RAIL_CACHE_TTL - timedelta(minutes=1)).isoformat()
    cache.values[key] = json.dumps(records)
    available = False
    quotes = await data_sources.load_transport("北京", "杭州", first)
    assert calls[-1][2] == first.isoformat()
    assert quotes["service_date"].tolist() == [first.isoformat()]
    assert quotes["transport_status"].tolist() == ["reference"]
    assert reference.read_text(encoding="utf-8") == original


async def test_rail_cache_outage_preserves_reference_status(monkeypatch, tmp_path):
    class UnavailableRedis:
        async def get(self, key):
            raise ConnectionError("unavailable")

    async def no_trains(*_):
        return pd.DataFrame()

    date = datetime.now(data_sources.CHINA_TIME).date()
    path = tmp_path / "rail.json"
    path.write_text(json.dumps([{
        "_key": "北京→杭州", "BeginTime": "08:00", "EndTime": "10:00",
        "Cost": 100, "service_date": date.isoformat(),
        "queried_at": datetime.now(data_sources.CHINA_TIME).isoformat(),
    }]), encoding="utf-8")
    monkeypatch.setattr(data_sources, "redis_client", UnavailableRedis())
    monkeypatch.setattr(data_sources, "TRANSPORT_FILE", path)
    monkeypatch.setattr(transport_client, "search_trains", no_trains)
    quotes = await data_sources.load_transport("北京", "杭州", date)
    assert quotes["transport_status"].tolist() == ["reference"]


async def test_hotel_cache_distinguishes_budget_and_excludes_estimates(cache, monkeypatch):
    calls = []

    class Hotels:
        async def search_hotels(self, city, *, max_price):
            calls.append(max_price)
            return [{"city": city, "numbed": "双人床", "is_reference": max_price == 100}]

        async def close(self):
            pass

    monkeypatch.setattr(data_sources, "RollingGoClient", Hotels)
    for budget in (500, 500.0, 300, 100, 100):
        result = await data_sources.load_hotels("杭州", budget)
        assert result["numbed"].tolist() == [2]
    assert calls == [500, 300, 100, 100]
    assert list(cache.ttls.values()) == [data_sources.HOTEL_TTL] * 2


@pytest.mark.parametrize(("retry_after", "attempts"), [("0", 2), ("30", 1)])
async def test_rail_http_retries_only_within_backoff_budget(monkeypatch, retry_after, attempts):
    seen = []

    def handle(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(429, headers={"Retry-After": retry_after})
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        monkeypatch.setattr(transport_client, "_client", client)
        if attempts == 2:
            assert (await transport_client._get(transport_client.TICKET_URL)).status_code == 200
        else:
            with pytest.raises(httpx.HTTPStatusError):
                await transport_client._get(transport_client.TICKET_URL)
    assert len(seen) == attempts
