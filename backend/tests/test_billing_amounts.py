import pytest
from fastapi import HTTPException

from app.services.billing_amounts import normalize_money
from app.services.billing_intents import explicit_items


@pytest.mark.parametrize("source,expected", [
    ("三十二块五", "32.50元"),
    ("十六元五角三分", "16.53元"),
    ("两百零三元", "203元"),
    ("二十点零五元", "20.05元"),
    ("￥1,200.50", "1200.50元"),
    ("早餐九块钱和打车二十三元", "早餐9元和打车23元"),
])
def test_normalize_currency(source, expected):
    assert normalize_money(source) == expected


@pytest.mark.parametrize("source", ["一百二元", "一千三元", "二十百元", "三点一二三元", "2.30元5角"])
def test_ambiguous_money(source):
    with pytest.raises(HTTPException):
        normalize_money(source)


def test_multi_item_only_when_every_item_is_explicit():
    items = explicit_items(normalize_money("帮我把福州早餐九块钱和打车二十三元都记了。"), "福州")
    assert [(item.amount, item.category) for item in items] == [(9, 2), (23, 1)]
    for query in ("福州早餐9元和打车23元不要记了", "福州早餐9元和泉州打车23元都记了",
                  "福州早餐9元和打车23元共32元都记了", "福州早餐9元和打车0元都记了"):
        assert explicit_items(query, "福州") is None


def test_explicit_gift_category_beats_model_guess():
    from app.agent.operation.schemas.bills import BillItem
    from app.services.smart_billing import SmartBillingService

    billing = SmartBillingService(None, 1, "test", "a" * 64)
    billing.stage("宁波", [BillItem(amount=96, category=5)])
    billing.stage("绍兴", [BillItem(amount=75, category=5)])
    billing._check_request("替我登记，宁波买礼物96元，绍兴景区门票75元。")
    assert billing.pending["宁波"][0].category == 3
    assert billing.pending["绍兴"][0].category == 5
