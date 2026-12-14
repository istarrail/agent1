import json

import httpx
import pytest

from app.agent.travel.data_source.rollinggo_client import RollingGoClient


@pytest.mark.parametrize("offers_hotel_tool", [True, False])
async def test_rollinggo_discovers_hotel_tool_before_calling(monkeypatch, offers_hotel_tool):
    methods = []

    def respond(request):
        message = json.loads(request.content)
        method = message["method"]
        methods.append(method)
        assert request.headers["Authorization"] == "Bearer test-key"
        if method == "initialize":
            result = {
                "protocolVersion": message["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "test-rollinggo", "version": "1"},
            }
        elif method == "notifications/initialized":
            return httpx.Response(202)
        elif method == "tools/list":
            tool = {"name": "searchHotels", "inputSchema": {"type": "object"}}
            result = {"tools": [tool] if offers_hotel_tool else []}
        else:
            assert method == "tools/call"
            assert message["params"]["name"] == "searchHotels"
            assert message["params"]["arguments"]["filterOptions"] == {"maxPricePerNight": 350}
            result = {
                "content": [{"type": "text", "text": json.dumps({"hotelInformationList": [
                    {"name": "Over budget", "price": {"lowestPrice": 400}},
                    {"name": "Available hotel", "price": {"lowestPrice": "320"}},
                ]})}],
            }
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": result})

    monkeypatch.setenv("ROLLINGGO_KEY", "test-key")
    client = RollingGoClient()
    await client.close()
    client._client = httpx.AsyncClient(
        headers={"Authorization": "Bearer test-key"}, transport=httpx.MockTransport(respond),
    )
    try:
        hotels = await client.search_hotels("杭州", max_price=350)
    finally:
        await client.close()
    assert methods[:3] == ["initialize", "notifications/initialized", "tools/list"]
    if offers_hotel_tool:
        assert methods[3:] == ["tools/call"]
        assert [(hotel["name"], hotel["price"]) for hotel in hotels] == [("Available hotel", 320)]
    else:
        assert len(methods) == 3
        assert hotels[0]["is_reference"] is True


async def test_rollinggo_timeout_returns_labeled_estimate(monkeypatch):
    from contextlib import asynccontextmanager
    from app.agent.travel.data_source import rollinggo_client

    @asynccontextmanager
    async def timeout(*args, **kwargs):
        raise TimeoutError
        yield

    monkeypatch.setenv("ROLLINGGO_KEY", "test-key")
    monkeypatch.setattr(rollinggo_client, "streamable_http_client", timeout)
    client = RollingGoClient()
    try:
        hotels = await client.search_hotels("杭州")
        assert hotels[0]["is_reference"] and hotels[0]["source_reason"] == "timeout"
        assert hotels[0]["lat"] is None and hotels[0]["lon"] is None
    finally:
        await client.close()
