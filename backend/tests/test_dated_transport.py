from datetime import datetime, timedelta

import pandas as pd

from app.agent.travel.data_source import data_sources, transport_client


async def test_rail_quotes_are_reused_by_date_and_old_data_is_reference(tmp_path, monkeypatch):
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

    cache = tmp_path / "rail.json"
    monkeypatch.setattr(data_sources, "TRANSPORT_FILE", cache)
    data_sources._write_json(cache, [{**row, "_key": "北京→杭州"}])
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

    records = data_sources._read_json(cache)
    for record in records:
        if record.get("service_date") == first.isoformat():
            record["queried_at"] = (now - data_sources.RAIL_CACHE_TTL - timedelta(minutes=1)).isoformat()
    data_sources._write_json(cache, records)
    available = False
    quotes = await data_sources.load_transport("北京", "杭州", first)
    assert calls[-1][2] == first.isoformat()
    assert quotes["service_date"].tolist() == [first.isoformat()]
    assert quotes["transport_status"].tolist() == ["reference"]
