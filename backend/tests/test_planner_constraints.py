from evaluation.metrics import has_time_conflict
from app.agent.travel.services.travel_plan_tool import plan_to_frontend
from app.agent.travel.services.planner_engine import Planner
from evaluation.fixtures import planning_data
import pytest
import random


@pytest.mark.parametrize('scenario,days,budget,expected', [('normal', 1, 2000, True), ('normal', 2, 2000, True), ('normal', 3, 2000, True), ('normal', 4, 2000, True), ('no_hotels', 2, 2000, False), ('no_return', 2, 2000, False), ('normal', 2, 50, False), ('late_return', 1, 2000, False), ('no_restaurants', 2, 2000, False)])
def test_real_planner_search_constraints(scenario, days, budget, expected):
    random.seed(42)
    cons = dict(start_city='北京', target_city='杭州', days=days, people_number=1, budget=budget, overall_budget=budget)
    planner = Planner(cons, planning_data(scenario=scenario))
    ok, result = planner.search()
    assert ok is expected
    if ok:
        assert len(result) == days
        assert not has_time_conflict(result)
        cost = sum(a['cost'] + sum(t['cost'] for t in a.get('transports', [])) for day in result for a in day['activities'])
        assert cost <= budget
        assert result[0]['activities'][0]['TrainID'] == 'G101'
        assert result[-1]['activities'][-1]['TrainID'] == 'G102'


def test_frontend_plan_cost_includes_local_transport():
    plan = {"people_number": 1, "itinerary": [{"day": 1, "activities": [{"type": "attraction", "position": "西湖", "start_time": "09:00", "end_time": "11:00", "cost": 80, "transports": [{"mode": "metro", "start_time": "08:30", "cost": 5}]}]}]}
    result = plan_to_frontend(plan)
    assert result["total_cost"] == 85
    assert result['itinerary'][0]['activities'][0]['position'] == '西湖'


def test_missing_both_directions_never_produces_a_cross_city_plan():
    cons = dict(start_city='北京', target_city='杭州', days=1, people_number=1, overall_budget=2000)
    data = planning_data()
    data['intercity_transport'] = data['intercity_transport'].iloc[:0]
    ok, result = Planner(cons, data).search()
    assert not ok
    assert not result['itinerary']
    assert '往返交通' in result['warning']


@pytest.mark.parametrize('slots,expected', [
    (dict(start_city='?', target_city='杭州', days=2), '补充或更正出发地'),
])
async def test_clarification_does_not_load_data(monkeypatch, slots, expected):
    from app.agent.travel.services import slot_filler, travel_plan_tool
    from app.agent.travel.tools.travel_plan import run_travel_plan

    async def fill_slots(self, query):
        return dict(slots, budget=1000, people_number=1)

    async def unexpected_data_load(cons):
        pytest.fail('Do not load data until the requirements are valid.')

    monkeypatch.setattr(slot_filler.SlotFillerService, 'fill_slots', fill_slots)
    monkeypatch.setattr(travel_plan_tool, 'load_data', unexpected_data_load)
    assert expected in await run_travel_plan("给我规划行程")


async def test_same_city_multiday_plan_uses_normal_hotel_budget_and_time_constraints(monkeypatch):
    import json
    from app.agent.travel.services import slot_filler, travel_plan_tool
    from app.agent.travel.tools.travel_plan import run_travel_plan
    from evaluation.fixtures import planning_data

    async def fill_slots(self, query):
        return dict(start_city='杭州', target_city='杭州', days=3,
                    budget=2000, overall_budget=2000, people_number=1,
                    required_attractions=[])

    async def load_data(cons):
        assert cons['start_city'] == cons['target_city'] == '杭州'
        return planning_data(start='杭州', target='杭州')

    monkeypatch.setattr(slot_filler.SlotFillerService, 'fill_slots', fill_slots)
    monkeypatch.setattr(travel_plan_tool, 'load_data', load_data)

    result = await run_travel_plan('请规划杭州三日游')

    payload = json.loads(result.removeprefix('⟦PLAN⟧').removesuffix('⟦/PLAN⟧'))
    assert payload['days'] == 3
    assert payload['total_cost'] <= 2000
    assert sum(activity['type'] == 'accommodation'
               for day in payload['itinerary'] for activity in day['activities']) >= 2
    assert not has_time_conflict(payload['itinerary'])


async def test_unavailable_required_attractions_return_best_effort_plan_with_explanation(monkeypatch):
    from app.agent.travel.services import slot_filler, travel_plan_tool
    from app.agent.travel.tools.travel_plan import run_travel_plan
    from evaluation.fixtures import planning_data

    required = ['不存在的景点', *(f'杭州景点{i}' for i in range(8))]

    async def fill_slots(self, query):
        return dict(start_city='杭州', target_city='杭州', days=1,
                    budget=2000, overall_budget=2000, people_number=1,
                    required_attractions=required)

    async def load_data(cons):
        return planning_data(start='杭州', target='杭州')

    monkeypatch.setattr(slot_filler.SlotFillerService, 'fill_slots', fill_slots)
    monkeypatch.setattr(travel_plan_tool, 'load_data', load_data)

    result = await run_travel_plan('请规划杭州一日游，尽量安排我列出的景点')

    assert '已生成尽量满足要求的行程' in result
    assert '不存在的景点' in result
    assert '未能安排' in result
    assert '⟦PLAN⟧' in result
