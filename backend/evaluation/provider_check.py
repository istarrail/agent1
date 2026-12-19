"""Query the configured providers without Redis, local fixtures or reference quotes."""
import asyncio
import json
import logging
import random
from time import monotonic
from datetime import datetime, timedelta

import pandas as pd
from evaluation.metrics import has_time_conflict
from app.agent.travel.services.travel_plan_tool import search_itinerary, plan_to_frontend
from app.agent.travel.data_source import transport_client
from app.agent.travel.data_source.data_sources import AmapClient, RollingGoClient, CHINA_TIME, BED_CAPACITY, _usable_rides


async def main():
    logging.disable(logging.CRITICAL)
    amap, hotels = AmapClient(), RollingGoClient()
    now = datetime.now(CHINA_TIME)
    date = now.date() + timedelta(days=5)
    report = {"checked_at": now.isoformat(), "route": "上海→杭州", "outbound": date.isoformat()}
    frames = {}
    try:
        for name, fetch in (
            ("attractions", lambda: amap.search_attractions("杭州", limit=10)),
            ("restaurants", lambda: amap.search_restaurants("杭州", "杭州特色菜", limit=10)),
            ("hotels", lambda: hotels.search_hotels("杭州", max_price=800, limit=10)),
            ("outbound_rail", lambda: transport_client.search_trains("上海", "杭州", date.isoformat())),
            ("return_rail", lambda: transport_client.search_trains("杭州", "上海", (date + timedelta(days=1)).isoformat())),
        ):
            if name in ("attractions", "restaurants") and not amap.key:
                report[name] = {"usable": 0, "reason": "unconfigured"}
                continue
            try:
                async with asyncio.timeout(30):
                    result = await fetch()
                if name.endswith("_rail"):
                    rows = _usable_rides(result.to_dict("records"))
                    for row in rows:
                        day = date if name == "outbound_rail" else date + timedelta(days=1)
                        row.update(start_city=row["StartCity"], end_city=row["EndCity"], transport_type="train",
                                   transport_status="date_matched", source="12306", service_date=day.isoformat())
                    reason = result.attrs.get("source_reason")
                elif name == "hotels":
                    rows = [r for r in result if not r.get("is_reference") and r.get("price", 0) > 0]
                    rows = [{**r, "numbed": BED_CAPACITY.get(r["numbed"], 2)} for r in rows]
                    reason = result[0].get("source_reason") if result else None
                else:
                    rows = [r for r in result if r.get("name") and r.get("lat") and r.get("lon")]
                    reason = None
                frames[name] = pd.DataFrame(rows)
                report[name] = {"received": len(result), "usable": len(rows),
                                "reason": None if rows else reason or "no_usable_rows"}
            except Exception as error:
                report[name] = {"usable": 0, "reason": type(error).__name__}
    finally:
        await amap.close()
        await hotels.close()
        await transport_client.close_transport_client()
    if len(frames) == 5 and all(not frame.empty for frame in frames.values()):
        random.seed(20261214)
        cons = dict(start_city="上海", target_city="杭州", people_number=2, days=2,
                    budget=4000, overall_budget=4000, departure_date=date, return_date=date + timedelta(days=1))
        frames["intercity_transport"] = pd.concat([frames.pop("outbound_rail"), frames.pop("return_rail")])
        frames["accommodations"] = frames.pop("hotels")
        result = await search_itinerary(dict(cons=cons, data=frames, deadline=monotonic() + 30))
        plan = plan_to_frontend(result["plan"])
        if plan:
            days = plan["itinerary"]
            kinds = [a["type"] for d in days for a in d["activities"]]
            report["plan"] = dict(days=len(days), budget=4000, people=2, cost=plan["total_cost"],
                                  conflict=has_time_conflict(days), trains=kinds.count("train"),
                                  visits=kinds.count("attraction"), hotels=kinds.count("accommodation"))
        else:
            report["plan"] = {"reason": result["plan"].get("warning")}
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
