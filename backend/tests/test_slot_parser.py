import pytest

from app.agent.travel.services.slot_filler import SlotFillerService


def parser():
    return SlotFillerService.__new__(SlotFillerService)


def test_slot_parser_normalizes_aliases_and_numbers():
    result = parser()._parse("from:beijing\nto:hangzhou\ndays:三天3\nbudget:4000元\npeople:2人")
    assert result == {"start_city": "北京", "target_city": "杭州", "days": 3, "budget": 4000, "people_number": 2, "overall_budget": 4000}


def test_slot_parser_rejects_unknown_city_and_applies_defaults():
    result = parser()._parse("出发:火星\n目的:上海")
    assert result["start_city"] == "?"
    assert result["target_city"] == "上海"
    assert result["days"] == 1


def test_one_line_output_and_fixed_draft_keep_decimal_and_missing_slots():
    model = "出发:成都、目的:北京、天数:2、预算:8500、人数:?"
    result = parser()._parse(model, query="目的地：杭州\n总预算：1,500.20 元\n必去景点：西湖、灵隐寺")
    assert result["start_city"] == "成都"
    assert result["target_city"] == "杭州"
    assert result["days"] == 2
    assert result["budget"] == 1500.20
    assert result["people_number"] is None
    assert result["required_attractions"] == ["西湖", "灵隐寺"]


def test_structured_model_output_preserves_unknown_fields_and_rejects_negative_numbers():
    raw = '{"start_city":null,"target_city":"杭州市","days":2,"budget":-500,"people_number":1}'
    result = parser()._parse(raw, query="杭州旅行")
    assert result["start_city"] == "?"
    assert result["target_city"] == "杭州"
    assert result["budget"] is None
    assert result["days"] == 2
    assert result["people_number"] is None


@pytest.mark.parametrize(("query", "expected"), [
    ("帮我规划杭州一日游，总预算2000元", None),
    ("人均预算800元", None),
    ("我和朋友去杭州", None),
    ("人数：？\n两个人的预算先留空", None),
    ("杭州玩一天，2到3人", None),
    ("杭州玩一天，三人左右", None),
    ("杭州玩一天，两个人", 2),
    ("我一个人去杭州", 1),
    ("我独自去杭州", 1),
    ("杭州4天1人，一共1800元", 1),
    ("人数：3位", 3),
])
def test_planning_uses_party_size_stated_by_user(query, expected):
    assert parser()._parse('{"people_number":1}', query=query)["people_number"] == expected
