from datetime import datetime, timezone, timedelta
import jwt
import pytest
import httpx
from fastapi import FastAPI
from app.core.dependencies import get_session
from app.core.token import AuthHandler


@pytest.fixture
async def client(db_session):
    from app.routers import agent, user, trips, plans, budget, bills, notes, cities
    app = FastAPI()
    for module in (agent, user, trips, plans, budget, bills, notes, cities):
        app.include_router(module.router)
    async def session_override(): yield db_session
    app.dependency_overrides[get_session] = session_override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as c:
        yield c


@pytest.mark.parametrize('method,url,body', [('POST', '/agent/chat', {'query': '你好'}), ('GET', '/trips', None), ('GET', '/plans', None), ('GET', '/budget', None), ('GET', '/cities/lighted', None), ('GET', '/bills/1', None), ('GET', '/notes/1', None)])
async def test_protected_routes_require_auth(client, method, url, body):
    response = await client.request(method, url, json=body)
    assert response.status_code in (401, 403)


async def test_refresh_invalid_expired_wrong_type_and_valid(client):
    auth = AuthHandler()
    pair = auth.encode_login_token(12)
    expired = jwt.encode({'sub': '12', 'type': 2, 'exp': datetime.now(timezone.utc) - timedelta(seconds=1)}, auth.secret, algorithm='HS256')
    for token in ['malformed', expired, pair['access_token']]:
        assert (await client.post('/user/refresh-token', json={'refresh_token': token})).status_code == 401
    response = await client.post('/user/refresh-token', json={'refresh_token': pair['refresh_token']})
    assert response.status_code == 200
    assert auth.decode_access_token(response.json()['access_token']) == 12


async def test_agent_endpoint_injects_authenticated_user(client, monkeypatch):
    from app.routers import agent
    seen = []
    class FakeAgent:
        def __init__(self, **kwargs): seen.append(kwargs['user_id'])
        async def execute_stream(self, query): yield 'reply:' + query
    monkeypatch.setattr(agent, 'TracordAgent', FakeAgent)
    token = AuthHandler().encode_login_token(42)['access_token']
    result = await client.post('/agent/chat', json={'query': '你好'}, headers={'Authorization': 'Bearer ' + token})
    assert result.status_code == 200
    assert result.text == 'reply:你好'
    assert seen == [42]


@pytest.mark.parametrize("scenario", ["bare_text", "unknown_tool", "multiple_tools", "recover", "no_solution"])
async def test_supervisor_validates_execution_before_returning_sse(client, monkeypatch, scenario):
    import json

    from langchain.agents import create_agent
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from app.agent.tracord_agent import TracordAgent
    from app.agent.travel.tools.travel_plan import travel_plan
    from app.agent.travel.services import travel_plan_tool
    from evaluation.fixtures import planning_data
    from app.routers import agent

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    def routed(*names):
        return AIMessage(content="", tool_calls=[
            {"name": name, "args": {}, "id": f"call-{index}"}
            for index, name in enumerate(names)
        ])

    bare_text = AIMessage(content="杭州的饭钱已经登记。")
    first = {
        "bare_text": bare_text,
        "unknown_tool": routed("unknown_tool"),
        "multiple_tools": routed("operation_agent_tool", "travel_agent_tool"),
        "recover": bare_text,
        "no_solution": routed("travel_agent_tool"),
    }[scenario]
    second = routed("operation_agent_tool") if scenario == "recover" else first
    supervisor = Model(responses=[first, second, routed("operation_agent_tool")])
    calls = []

    class Operation:
        async def ainvoke(self, *args, **kwargs):
            calls.append("operation")
            return {"messages": [AIMessage(content="账单已登记。")]}

    async def over_budget(cons):
        calls.append("plan")
        return planning_data()

    monkeypatch.setattr(travel_plan_tool, "load_data", over_budget)
    monkeypatch.setattr(agent, "TracordAgent", lambda **kwargs: TracordAgent(
        **kwargs, model=supervisor, children={
            "operation": Operation(),
            "travel": create_agent(Model(responses=[routed("travel_plan")]), tools=[travel_plan]),
        },
    ))

    query = ("出发地：北京\n目的地：杭州\n天数：2\n人数：2\n总预算：50"
             if scenario == "no_solution" else "昨晚杭州餐费86元，帮我登记。")
    token = AuthHandler().encode_login_token(42)["access_token"]
    response = await client.post("/agent/chat", json={"query": query}, headers={
        "Authorization": f"Bearer {token}", "Accept": "text/event-stream",
    })
    assert response.status_code == 200
    frames = response.text.strip().split("\n\n")
    assert frames[-1].startswith("event: done")
    result = json.loads(frames[-2].splitlines()[1][6:])["result"]
    if scenario == "no_solution":
        assert calls == ["plan"]
        assert result["status"] == "no_solution"
        assert result["code"] == "no_feasible_plan"
        assert supervisor.i == 1
    elif scenario == "recover":
        assert calls == ["operation"]
        assert result["status"] == "success"
        assert supervisor.i == 2
    else:
        assert calls == []
        assert result["status"] == "model_error"
        assert result["code"] == "invalid_route"
        assert supervisor.i == 2


async def test_business_api_cross_user_read_write_delete(client, db_session):
    from app.models import User
    async with db_session.begin():
        users = [User(id=i, username=f'u{i}', email=f'u{i}@example.com', password='') for i in (1, 2)]
        for u in users: u._password = 'fake'
        db_session.add_all(users)
    def headers(user): return {'Authorization': 'Bearer ' + AuthHandler().encode_login_token(user)['access_token']}
    assert (await client.post('/trips/add', json={'adcode': '330100'}, headers=headers(1))).status_code == 200
    trips = (await client.get('/trips', headers=headers(1))).json()['trips']
    trip_id = trips[0]['id']
    assert (await client.get('/trips', headers=headers(2))).json()['trips'] == []
    assert (await client.get(f'/trips/{trip_id}', headers=headers(2))).status_code == 400
    assert (await client.delete(f'/trips/{trip_id}', headers=headers(2))).status_code == 400
    assert (await client.get(f'/trips/{trip_id}', headers=headers(1))).status_code == 200


@pytest.fixture
async def planning_users(db_session):
    from app.models import User
    async with db_session.begin():
        for i in (1, 2):
            u = User(id=i, username=f'u{i}', email=f'u{i}@example.com', password='')
            u._password = 'fake'
            db_session.add(u)
    return lambda i: {'Authorization': 'Bearer ' + AuthHandler().encode_login_token(i)['access_token']}


async def test_planning_draft_saved_data_format_precision_and_isolation(client, planning_users):
    headers = planning_users(1)
    async def save_plan(user, city, content):
        assert (await client.post('/plans/set', headers=planning_users(user), json={'adcode': city, 'content': content})).status_code == 200
    await save_plan(1, '330100', ' 去西湖看日落 ')
    await save_plan(2, '330100', '其他用户的秘密计划')
    await save_plan(1, '310000', '另一个城市的计划')
    for user, city, category, amount, custom in [
        (1, '330100', 6, '0.10', '  保险\n费用  '),
        (1, '330100', 2, '1000.20', None),
        (1, '330100', 1, '500.00', None),
        (2, '330100', 1, '9999', None),
        (1, '310000', 1, '8888', None),
    ]:
        r = await client.post('/budget/set', headers=planning_users(user), json={
            'adcode': city, 'category': category, 'amount': amount, 'custom_category': custom,
        })
        assert r.status_code == 200
    before = [(await client.get(path, headers=headers)).json() for path in ('/plans', '/budget')]
    response = await client.get('/plans/330100/ai-draft', headers=headers)
    assert response.status_code == 200
    assert response.json() == {'query': '\n'.join([
        '请帮我规划去杭州的旅行行程。', '目的地：杭州', '总预算：1500.30 元',
        '分类预算参考：交通 500.00 元、餐饮 1000.20 元、保险 费用 0.10 元',
        '已有计划：', '去西湖看日落',
    ]), 'truncated': False}
    assert [(await client.get(path, headers=headers)).json() for path in ('/plans', '/budget')] == before
    assert (await client.get('/plans/310000/ai-draft', headers=planning_users(2))).status_code == 404


@pytest.mark.parametrize('with_plan', [True, False])
async def test_planning_draft_accepts_plan_or_budget_only(client, planning_users, with_plan):
    headers = planning_users(1)
    if with_plan:
        await client.post('/plans/set', headers=headers, json={'adcode': '330100', 'content': '上海出发，两人三天'})
    else:
        await client.post('/budget/set', headers=headers, json={'adcode': '330100', 'category': 1, 'amount': '500'})
    response = await client.get('/plans/330100/ai-draft', headers=headers)
    assert response.status_code == 200
    query = response.json()['query']
    assert ('总预算：未设置' if with_plan else '总预算：500.00 元') in query
    assert ('上海出发，两人三天' if with_plan else '已有计划：\n未填写') in query


async def test_planning_draft_auth_missing_data_and_unknown_city(client, planning_users):
    assert (await client.get('/plans/330100/ai-draft')).status_code in (401, 403)
    assert (await client.get('/plans/330100/ai-draft', headers=planning_users(1))).status_code == 404
    assert (await client.get('/plans/999999/ai-draft', headers=planning_users(1))).status_code == 422


@pytest.mark.parametrize('content', ['长计划' * 1500, '🌅日落' * 1500])
async def test_planning_draft_long_notes_fit_chat_and_browser(client, planning_users, content):
    from app.schemas.agent import ChatRequest
    headers = planning_users(1)
    content += '\n必去景点：西湖'
    assert (await client.post('/plans/set', headers=headers, json={'adcode': '330100', 'content': content})).status_code == 200
    response = await client.get('/plans/330100/ai-draft', headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data['truncated'] is True
    assert data['query'].endswith('…')
    assert '\n必去景点：西湖\n' in data['query']
    assert len(data['query'].encode('utf-16-le')) // 2 <= 1000
    assert ChatRequest(query=data['query']).query == data['query']
    assert (await client.get('/plans/330100', headers=headers)).json()['content'] == content


async def test_saved_draft_reaches_real_planner_with_hard_constraints(client, planning_users, monkeypatch):
    import json
    from evaluation.fixtures import planning_data
    from app.agent.travel.services import travel_plan_tool

    loads = []

    async def data(cons):
        loads.append(cons)
        return planning_data(cons['start_city'], cons['target_city'])

    monkeypatch.setattr(travel_plan_tool, 'load_data', data)
    headers = planning_users(1)
    assert (await client.post('/plans/set', headers=headers, json={
        'adcode': '330100', 'content': '出发地：北京\n天数：1\n人数：1\n必去景点：杭州景点7',
    })).status_code == 200
    assert (await client.post('/budget/set', headers=headers, json={
        'adcode': '330100', 'category': 1, 'amount': '320.20',
    })).status_code == 200
    draft = (await client.get('/plans/330100/ai-draft', headers=headers)).json()['query']
    body = {'query': draft, 'mode': 'travel_plan'}
    assert (await client.post('/agent/chat', json=body)).status_code in (401, 403)
    response = await client.post('/agent/chat', headers=headers, json=body)
    assert response.status_code == 200
    payload = json.loads(response.text.removeprefix('⟦PLAN⟧').removesuffix('⟦/PLAN⟧'))
    assert payload['total_cost'] <= 320.20
    assert '杭州景点7' in {a['position'] for d in payload['itinerary'] for a in d['activities']}
    assert loads[0]['budget'] == 320.20

    body['query'] = draft.replace('320.20', '199.99')
    response = await client.post('/agent/chat', headers=headers, json=body)
    assert '没有找到符合预算' in response.text
    assert '⟦PLAN⟧' not in response.text

    body['query'] = draft.replace('杭州景点7', '不存在的景点')
    response = await client.post('/agent/chat', headers=headers, json=body)
    assert '⟦PLAN⟧' in response.text
    assert '已生成尽量满足要求的行程' in response.text
    assert '目的地数据中未找到：不存在的景点' in response.text


@pytest.mark.parametrize("mode", ["travel_plan", "chat"])
async def test_dated_planning_sse_preserves_partial_and_clarification(client, planning_users, monkeypatch, mode):
    import asyncio
    import json
    from datetime import datetime, timedelta

    from app.agent.travel.data_source import data_sources
    from app.agent.travel.services import travel_plan_tool
    from app.agent.travel.tools.travel_plan import run_travel_plan
    from app.routers import agent
    from evaluation.fixtures import planning_data

    departure = datetime.now(data_sources.CHINA_TIME).date() + timedelta(days=1)
    returning = departure + timedelta(days=1)
    calls = []

    async def load_pois(city):
        return planning_data()["attractions"]

    async def load_restaurants(city):
        return planning_data()["restaurants"]

    async def load_hotels(city, max_price):
        return planning_data()["accommodations"].assign(is_reference=True, source="reference", source_reason="timeout")

    async def load_transport(start, end, travel_date):
        calls.append((start, end, travel_date))
        rides = planning_data()["intercity_transport"]
        return rides[rides["start_city"] == start].assign(
            service_date=travel_date.isoformat(), transport_status="date_matched",
            queried_at=datetime.now(data_sources.CHINA_TIME).isoformat(),
        )

    class PlanningAgent:
        def __init__(self, **kwargs):
            pass

        async def execute_stream(self, query):
            yield await asyncio.create_task(run_travel_plan(query))

    monkeypatch.setattr(agent, "TracordAgent", PlanningAgent)
    monkeypatch.setattr(data_sources, "load_attractions", load_pois)
    monkeypatch.setattr(data_sources, "load_restaurants", load_restaurants)
    monkeypatch.setattr(data_sources, "load_hotels", load_hotels)
    monkeypatch.setattr(data_sources, "load_transport", load_transport)
    headers = {**planning_users(1), "Accept": "text/event-stream"}
    query = (
        f"出发地：北京\n目的地：杭州\n天数：2\n人数：1\n总预算：2000 元"
        f"\n出发日期：{departure}\n必去景点：不存在的景点"
    )

    async def result(text, stages):
        response = await client.post("/agent/chat", headers=headers, json={"query": text, "mode": mode})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        frames = [frame.splitlines() for frame in response.text.strip().split("\n\n")]
        assert [frame[0] for frame in frames] == [
            "event: start", *(["event: stage"] * len(stages)), "event: result", "event: done",
        ]
        assert all(json.loads(frame[1][6:])["version"] == 1 for frame in frames)
        assert [json.loads(frame[1][6:])["stage"] for frame in frames[1:-2]] == stages
        return json.loads(frames[-2][1][6:])["result"]

    outcome = await result(query, ["slots", "data", "search"])
    assert outcome["status"] == "partial"
    assert outcome["data"]["unmet_attractions"] == ["不存在的景点"]
    assert set(calls) == {("北京", "杭州", departure), ("杭州", "北京", returning)}
    days = outcome["data"]["itinerary"]
    hotel = next(act for day in days for act in day["activities"] if act["type"] == "accommodation")
    assert hotel["source_status"] == "reference" and hotel["source_reason"] == "timeout"
    assert [day["date"] for day in days] == [departure.isoformat(), returning.isoformat()]
    for day, train in ((days[0], days[0]["activities"][0]), (days[-1], days[-1]["activities"][-1])):
        assert train["service_date"] == day["date"]
        assert train["transport_status"] == "date_matched"
        assert train["queried_at"]

    calls.clear()
    outcome = await result(query.replace(departure.isoformat(), "2026-02-30"), ["slots"])
    assert outcome["status"] == "clarification"
    assert outcome["data"]["missing_fields"] == ["出发日期"]
    assert calls == []


@pytest.mark.parametrize("mode", ["travel_plan", "chat"])
async def test_planning_draft_resumes_preserves_constraints_and_rejects_stale_or_other_user_updates(
    client, planning_users, monkeypatch, mode,
):
    import json

    from app.agent.travel.services import planning_revision, slot_filler, travel_plan_tool
    from evaluation.fixtures import planning_data

    seen = []

    async def fill_slots(self, query):
        return self._parse("", query=query)

    async def load(cons):
        seen.append(cons)
        return planning_data()

    monkeypatch.setattr(slot_filler.SlotFillerService, "fill_slots", fill_slots)
    monkeypatch.setattr(travel_plan_tool, "load_data", load)

    async def parse_edit(prompt):
        if "把 2600 元作为上限" in prompt:
            return '{"总预算":"2600 元"}'
        return '{"user_id":"1"}'

    monkeypatch.setattr(planning_revision, "_call_llm", parse_edit)

    async def submit(query, draft=None, user=1):
        return await client.post("/agent/chat", headers={**planning_users(user), "Accept": "text/event-stream"},
                                 json={"query": query, "mode": mode, "remember_plan": True, **(draft or {})})

    def outcome(response):
        assert response.status_code == 200
        return json.loads(response.text.strip().split("\n\n")[-2].splitlines()[1][6:])["result"]

    initial = outcome(await submit("帮我规划去杭州的行程\n出发地：北京\n目的地：杭州\n天数：2\n总预算：2000\n必去景点：杭州景点7"))
    assert initial["status"] == "clarification"
    assert initial["data"]["missing_fields"] == ["人数"]
    assert seen == []
    draft = initial["data"]["draft"]
    assert draft["revision"] == 1
    assert (await submit("2", draft, user=2)).status_code == 404

    plan = outcome(await submit("人数 2 人" if mode == "chat" else "2", draft))
    assert plan["status"] == "success"
    assert plan["data"]["people"] == 2
    assert plan["data"]["draft"] == {**draft, "revision": 2}
    assert (await submit("预算改成 2500", draft)).status_code == 409

    revised = outcome(await submit("预算改成 2500；第二天不去杭州景点7了", plan["data"]["draft"]))
    assert revised["status"] == "success"
    assert revised["data"]["draft"] == {**draft, "revision": 3}
    assert seen[-1]["start_city"] == "北京"
    assert seen[-1]["people_number"] == 2
    assert seen[-1]["budget"] == 2500
    assert seen[-1]["required_attractions"] == ["杭州景点7"]
    itinerary = revised["data"]["itinerary"]
    assert any(item["position"] == "杭州景点7" for item in itinerary[0]["activities"])
    assert all(item["position"] != "杭州景点7" for item in itinerary[1]["activities"])

    unchanged = outcome(await submit("预算随便改一下", revised["data"]["draft"]))
    assert unchanged["status"] == "clarification"
    assert unchanged["data"]["draft"] == revised["data"]["draft"]
    assert len(seen) == 2

    spoken = outcome(await submit("把 2600 元作为上限", revised["data"]["draft"]))
    assert spoken["data"]["draft"]["revision"] == 4
    assert seen[-1]["budget"] == 2600


def test_draft_edits_add_remove_and_replace_destination():
    from app.agent.travel.services.planning_revision import revise_constraints

    original = {"target_city": "杭州", "budget": 2000, "required_attractions": ["灵隐寺"]}
    updated = revise_constraints(original, "不想去灵隐寺了；加一个宋城")
    assert updated["required_attractions"] == ["宋城"]
    assert updated["excluded_attractions_by_day"] == {"all": ["灵隐寺"]}
    changed_city = revise_constraints(updated, "换成去南京")
    assert changed_city["target_city"] == "南京"
    assert changed_city["required_attractions"] == []
    assert "excluded_attractions_by_day" not in changed_city
    assert changed_city["budget"] == 2000


async def test_sse_delivers_progress_before_completion_and_cancels_on_close():
    import asyncio

    from app.agent.observability import report_progress
    from app.routers.agent import _chat_response

    pending = asyncio.Event()
    closed = asyncio.Event()

    async def workflow():
        try:
            report_progress("data")
            await pending.wait()
            yield "finished"
        finally:
            closed.set()

    body = _chat_response(workflow(), True, "test").body_iterator
    assert (await anext(body)).startswith("event: start")
    assert (await asyncio.wait_for(anext(body), 2)).startswith("event: stage")
    assert not pending.is_set()
    await body.aclose()
    assert closed.is_set()


async def test_planning_replays_committed_result_after_stream_break(client, db_session, planning_users, monkeypatch):
    import json
    from uuid import uuid4

    from app.agent.travel.services import travel_plan_tool
    from app.models import PlanningDraft
    from app.routers import agent
    from evaluation.fixtures import planning_data

    budgets = []

    async def load_data(constraints):
        budgets.append(constraints["budget"])
        return planning_data()

    monkeypatch.setattr(travel_plan_tool, "load_data", load_data)
    headers = {**planning_users(1), "Accept": "text/event-stream"}

    async def submit(body, user=1):
        return await client.post("/agent/chat", json=body, headers={**headers, **planning_users(user)})

    def result(response):
        assert response.status_code == 200
        frames = response.text.strip().split("\n\n")
        assert frames[-1].startswith("event: done")
        return json.loads(frames[-2].splitlines()[1][6:])["result"]

    initial = {
        "query": "出发地：北京\n目的地：杭州\n天数：2\n人数：2\n总预算：2000",
        "mode": "travel_plan", "remember_plan": True, "request_id": str(uuid4()),
    }
    created = result(await submit(initial))
    draft = created["data"]["draft"]
    assert result(await submit(initial)) == created
    assert budgets == [2000]

    update = {"query": "预算改成 2500", "request_id": str(uuid4()), **draft}
    emit = agent._event
    dropped = {}

    def drop_result(name, **payload):
        if name == "result":
            dropped.update(payload["result"])
            raise ConnectionError("stream stopped after commit")
        return emit(name, **payload)

    with monkeypatch.context() as patch:
        patch.setattr(agent, "_event", drop_result)
        with pytest.raises(ConnectionError, match="stream stopped after commit"):
            await submit(update)

    replay = result(await submit(update))
    assert replay == dropped
    assert replay["status"] == "success"
    assert replay["data"]["draft"] == {**draft, "revision": 2}
    assert (await submit({**update, "query": "预算改成 2600"})).status_code == 409
    assert (await submit({**update, "revision": 2})).status_code == 409
    assert (await submit({**update, "request_id": str(uuid4())})).status_code == 409
    assert (await submit(update, user=2)).status_code == 404
    assert budgets == [2000, 2500]
    async with db_session.begin():
        saved = await db_session.get(PlanningDraft, (1, draft["thread_id"]), populate_existing=True)
        assert saved.revision == 2 and saved.constraints["budget"] == 2500


@pytest.mark.parametrize("failure", ["missing_return", "search_limit"])
async def test_interrupted_planning_keeps_draft_retryable(client, db_session, planning_users, monkeypatch, failure):
    import json
    from uuid import uuid4

    from app.agent.travel.services import planner_engine, travel_plan_tool
    from app.models import PlanningSubmission
    from app.services.planning_drafts import PlanningDraftStore
    from evaluation.fixtures import planning_data

    ready = False

    async def load_data(_):
        return planning_data(scenario="no_return" if failure == "missing_return" and not ready else "normal")

    monkeypatch.setattr(travel_plan_tool, "load_data", load_data)
    draft = await PlanningDraftStore(db_session, 1).save({
        "start_city": "北京", "target_city": "杭州", "days": 2, "people_number": 1,
        "budget": 2000, "overall_budget": 2000,
    }, None, None)
    body = {"query": "预算改成 2500", "mode": "travel_plan", "request_id": str(uuid4()), **draft}

    async def submit():
        response = await client.post("/agent/chat", json=body,
                                     headers={**planning_users(1), "Accept": "text/event-stream"})
        assert response.status_code == 200
        frames = response.text.strip().split("\n\n")
        assert frames[-1].startswith("event: done")
        return json.loads(frames[-2].splitlines()[1][6:])["result"]

    with monkeypatch.context() as patch:
        if failure == "search_limit":
            patch.setattr(planner_engine, "TIME_LIMIT", 0)
        result = await submit()
    assert result["status"] == "tool_error"
    if failure == "missing_return":
        assert result["code"] == "planning_data_unavailable" and result["retryable"]
        assert result["data"]["source_issues"] == [{"source": "返程铁路", "reason": "empty"}]
    else:
        assert result["code"] == "planning_search_limit" and not result["retryable"]
    assert (await PlanningDraftStore(db_session, 1).load(draft["thread_id"], 1))["budget"] == 2000
    async with db_session.begin():
        assert await db_session.get(PlanningSubmission, (1, body["request_id"])) is None
    ready = True
    result = await submit()
    assert result["status"] == "success" and result["data"]["draft"]["revision"] == 2


async def test_planning_draft_concurrent_updates_commit_only_one_revision(db_session, planning_users):
    from asyncio import gather

    from fastapi import HTTPException
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.services.planning_drafts import PlanningDraftStore

    draft = await PlanningDraftStore(db_session, 1).save({"budget": 2000}, None, None)
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)

    async def revise(budget):
        async with factory() as session:
            store = PlanningDraftStore(session, 1)
            try:
                await store.save({"budget": budget}, **draft)
            except HTTPException as error:
                assert error.status_code == 409
                return None
            return budget

    results = await gather(revise(2500), revise(3000))
    assert results.count(None) == 1
    saved = await PlanningDraftStore(db_session, 1).load(draft["thread_id"], 2)
    assert saved["budget"] == next(budget for budget in results if budget is not None)


async def test_billing_requires_committed_receipt(client, planning_users, monkeypatch):
    import json

    from app.routers import agent

    class BillingWithoutWrite:
        def __init__(self, **kwargs):
            pass

        async def execute_stream(self, query):
            yield "已在北京记账一笔。"

    monkeypatch.setattr(agent, "TracordAgent", BillingWithoutWrite)
    response = await client.post(
        "/agent/chat", headers={**planning_users(1), "Accept": "text/event-stream"},
        json={"query": "今天在北京坐地铁用了12块，算到交通开销里。"},
    )
    assert response.status_code == 200
    result = next(line[6:] for line in response.text.splitlines()
                  if line.startswith("data: ") and '"result":' in line)
    outcome = json.loads(result)["result"]
    assert outcome["status"] == "tool_error" and outcome["code"] == "billing_receipt_missing"


async def test_smart_bill_rolls_back_second_write_then_replays_committed_receipt(
    client, db_session, planning_users, monkeypatch,
):
    import json
    from uuid import uuid4

    from sqlalchemy import text
    from app.agent.operation.tools.smart_bill import smart_add_bill_tool
    from app.routers import agent

    calls = []

    class BillingAgent:
        def __init__(self, *, billing, **_):
            self.tool = smart_add_bill_tool(billing)

        async def execute_stream(self, query):
            calls.append(query)
            yield await self.tool.ainvoke({
                'city_name': '杭州',
                'bills': [{'amount': '20.10', 'category': 2}, {'amount': '35.50', 'category': 1}],
            })

    monkeypatch.setattr(agent, 'TracordAgent', BillingAgent)
    headers = planning_users(1)
    body = {'query': '记账：杭州餐饮20.10元、打车35.50元', 'request_id': str(uuid4())}

    async def counts():
        async with db_session.begin():
            return tuple([
                await db_session.scalar(text(f'SELECT count(*) FROM {table}'))
                for table in ('bills', 'trips', 'light_cities', 'bill_submissions')
            ])

    async with db_session.begin():
        await db_session.execute(text(
            "CREATE TRIGGER reject_second_bill BEFORE INSERT ON bills "
            "WHEN NEW.category = 1 BEGIN SELECT RAISE(ABORT, 'test failure'); END"
        ))
    failed = await client.post('/agent/chat', headers={**headers, "Accept": "text/event-stream"}, json=body)
    assert failed.status_code == 200
    result_frame = failed.text.strip().split("\n\n")[-2]
    assert result_frame.startswith("event: result\n")
    outcome = json.loads(result_frame.splitlines()[1][6:])["result"]
    assert outcome["status"] == "tool_error" and outcome["code"] == "billing_write_failed"
    assert outcome["retryable"]
    assert await counts() == (0, 0, 0, 0)

    async with db_session.begin():
        await db_session.execute(text('DROP TRIGGER reject_second_bill'))
    committed = await client.post('/agent/chat', headers=headers, json=body)
    assert '55.60元' in committed.text
    replay = await client.post('/agent/chat', headers=headers, json=body)
    assert replay.text == committed.text
    assert len(calls) == 2  # The replay bypassed the model.
    assert await counts() == (2, 1, 1, 1)
    conflict = await client.post('/agent/chat', headers=headers, json={**body, 'query': '另一条消息'})
    assert conflict.status_code == 409
    assert await counts() == (2, 1, 1, 1)

    assert (await client.post('/agent/chat', headers=planning_users(2), json=body)).text == committed.text
    assert await counts() == (4, 2, 2, 2)
    assert (await client.post('/agent/chat', headers=headers, json={**body, 'request_id': str(uuid4())})).text == committed.text
    assert await counts() == (6, 2, 2, 3)


async def test_concurrent_smart_bill_submissions_write_once(db_session, planning_users):
    from asyncio import gather
    from uuid import uuid4

    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.agent.operation.schemas.bills import BillItem
    from app.models import Bill, BillSubmission
    from app.services.smart_billing import SmartBillingService

    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    request_id = str(uuid4())
    bills = [BillItem(amount='35.50', category=1)]

    async def submit():
        async with factory() as session:
            return await SmartBillingService(session, 1, request_id, 'a' * 64).record('杭州', bills)

    first, second = await gather(submit(), submit())
    assert first == second
    async with db_session.begin():
        assert await db_session.scalar(select(func.count()).select_from(Bill)) == 1
        assert await db_session.scalar(select(func.count()).select_from(BillSubmission)) == 1
