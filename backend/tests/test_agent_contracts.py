from app.agent.contracts import AgentRequest, AgentResult, AgentStatus
from app.agent.results import result_to_text, text_to_result
from app.agent.router import Intent, IntentRouter


def test_agent_result_round_trip_preserves_status_and_metadata():
    result = AgentResult(
        status=AgentStatus.CLARIFICATION,
        message="请补充出发地",
        data={"missing": ["start_city"]},
        retryable=False,
        code="missing_slots",
    )

    decoded = text_to_result(result_to_text(result))

    assert decoded == result
    assert AgentRequest("req-1", 7, "规划行程").user_id == 7


def test_router_handles_known_intents_and_leaves_ambiguous_queries_for_supervisor():
    router = IntentRouter()

    assert router.classify("你好").intent is Intent.CHAT
    assert router.classify("帮我规划杭州三天旅行").intent is Intent.TRAVEL_PLAN
    assert router.classify("查一下账单").intent is Intent.BILL_QUERY
    assert router.classify("今天怎么样").confidence < 0.9
    assert router.classify("今天在北京坐地铁用了12块，算到交通开销里。").intent is Intent.BILLING
    assert router.classify("昨晚在杭州吃饭花了86元，帮我登记到这次旅行里。").intent is Intent.BILLING
    assert router.classify("地铁花了12元，可以算到交通开销里吗？").intent is Intent.SUPERVISOR
    assert router.classify("地铁花了12元，先不要计入交通开销。").intent is Intent.SUPERVISOR
    assert router.classify("杭州今天午餐花了80元").intent is Intent.BILLING
    for query in ("杭州午餐花了80元，贵吗？", "别记账，杭州午餐花了80元", "杭州午餐预算80元",
                  "如果杭州午餐花了80元怎么办", "杭州午餐花了80元，查一下账单"):
        assert router.classify(query).intent is not Intent.BILLING


def test_chat_shortcuts_do_not_hide_business_requests():
    router = IntentRouter()
    for query in ("晚上好，祝你一切顺利。", "好累，陪我说说话吧", "能给我讲个笑话吗？"):
        assert router.classify(query).intent is Intent.CHAT
    for query in ("早上好，帮我规划杭州行程", "聊聊我的账单", "记账：杭州饭费50元，讲个笑话",
                  "聊聊北京有哪些景点", "帮我点亮重庆，再陪我聊聊天"):
        assert router.classify(query).intent is not Intent.CHAT
    assert router.classify("上次去南京一共花了多少钱？").intent is Intent.BILL_QUERY
    assert router.classify("看看北京的消费明细。").intent is Intent.BILL_QUERY
    assert router.classify("去南京要花多少钱？").intent is Intent.SUPERVISOR
    assert router.classify("早安", "travel_plan").intent is Intent.TRAVEL_PLAN
