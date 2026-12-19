import pytest
from fastapi import HTTPException

from app.agent.contracts import AgentResult, AgentStatus
from app.agent.operation.schemas.bills import BillItem
from app.agent.travel.services.planning_revision import revise_constraints, looks_like_revision
from app.services.billing_batches import parse_batch
from app.services.smart_billing import SmartBillingService


def test_cross_city_equal_amounts_reject_merged_model_output():
    service = SmartBillingService(None, 1, "test", "a" * 64)
    service.stage("杭州", [BillItem(amount=20, category=2), BillItem(amount=20, category=1)])
    with pytest.raises(HTTPException):
        service._check_request("记账：杭州午餐20元，北京打车20元")


@pytest.mark.parametrize("query", [
    "在西宁打车三次，每次12元，分两笔记账。",
    "在西宁打车51次，每次12元，分51笔记账。",
    "记账：宁波早饭10元，公交3元，一共14元。",
    "记账：宁波早饭10元，公交3元，合计13元，别记。",
    "两笔都帮我记上，苏州午餐5元，杭州咖啡5元，南京早餐5元。",
])
def test_invalid_batch_rejected(query):
    result = parse_batch(query)
    assert isinstance(result, AgentResult) and result.status == AgentStatus.CLARIFICATION


def test_people_history_and_destination_scope():
    old = {"people_number": 2, "target_city": "武汉", "start_city": "长沙", "days": 2, "budget": 3600,
           "required_attractions": ["黄鹤楼"], "excluded_attractions_by_day": {"all": ["东湖"]}}
    query = "这趟不去武汉了，改去南昌，其他都不动。"
    assert looks_like_revision(query)
    new = revise_constraints(old, query)
    assert new["target_city"] == "南昌" and not new["required_attractions"]
    assert "excluded_attractions_by_day" not in new and old["target_city"] == "武汉"
    with pytest.raises(ValueError):
        revise_constraints(new, query)
    with pytest.raises(ValueError):
        revise_constraints(old, "把人数改回原来的吧")
    more = revise_constraints(revise_constraints(new, "人数改为3人"), "人数改为4人")
    assert revise_constraints(more, "人数改回原来的")["people_number"] == 2
    assert revise_constraints(more, "人数改回上一版")["people_number"] == 3
    assert revise_constraints(more, "人数还是改回原来的两人吧。")["people_number"] == 2
    with pytest.raises(ValueError):
        revise_constraints(more, "如果改去宁波怎么样？")
