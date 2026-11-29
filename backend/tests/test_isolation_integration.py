from decimal import Decimal
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from app.models import User
from app.crud.trips import TripsRepository
from app.crud.bills import BillsRepository
from app.crud.notes import NotesRepository
from app.crud.cities import CitiesRepository
from app.crud.plans import PlanRepository
from app.crud.budget import BudgetRepository
from app.services.bills import BillsService
from app.services.notes import NotesService
from app.services.trips import TripsService
from app.services.cities import CitiesService


@pytest.fixture
async def owned(db_session):
    async with db_session.begin():
        db_session.add_all([User(id=i, username=f'u{i}', email=f'u{i}@example.com', password='') for i in (1, 2)])
        # Password field must remain non-null without expensive hashing.
        for obj in db_session.new:
            obj._password = 'not-a-real-password'
    trips, bills, notes = TripsRepository(db_session), BillsRepository(db_session), NotesRepository(db_session)
    trip = await trips.add_trip(1, '330100')
    bill = await bills.add_bill(trip.id, Decimal('20'), 1)
    note = await notes.add_note(trip.id, 'private')
    return SimpleNamespace(trips=trips, bills=bills, notes=notes, trip=trip, bill=bill, note=note, session=db_session)


async def test_cross_user_bill_and_note_read_write_delete(owned):
    o = owned
    bills, notes = BillsService(o.bills, o.trips), NotesService(o.notes, o.trips)
    calls = [bills.get_bill(2, o.bill.id), bills.delete_bill(2, o.bill.id), bills.update_bill(2, o.bill.id, Decimal('900'), 1), bills.add_bill(2, o.trip.id, Decimal('900'), 1), bills.delete_trip_bill(2, o.trip.id), notes.get_note(2, o.note.id), notes.delete_note(2, o.note.id), notes.add_note(2, o.trip.id, 'intrusion')]
    for call in calls:
        with pytest.raises(HTTPException):
            await call
    assert (await bills.get_bill(1, o.bill.id)).amount == 20
    assert (await notes.get_note(1, o.note.id)).content == 'private'


async def test_cross_user_trip_and_city_deletion(owned):
    o = owned
    service = TripsService(o.trips, o.bills, o.notes)
    for call in [service.get_trip(2, o.trip.id), service.delete_trip(2, o.trip.id)]:
        with pytest.raises(HTTPException): await call
    assert await service.get_trips(2) == []
    repo = CitiesRepository(o.session)
    await repo.light_cities(1, '330100')
    cities = CitiesService(repo, o.trips, o.bills, o.notes)
    with pytest.raises(HTTPException): await cities.unlight_city(2, '330100')
    assert await repo.is_lighted(1, '330100')
    assert await cities.get_lighted_cities(2) == []


async def test_plan_and_budget_cross_user_upsert_read_delete(owned):
    plans, budgets = PlanRepository(owned.session), BudgetRepository(owned.session)
    a = await plans.set_plan(1, '330100', 'private')
    await plans.set_plan(2, '330100', 'other')
    assert (await plans.get_plan(1, '330100')).content == 'private'
    assert not await plans.delete_plan(2, a.id)
    budget = await budgets.set_budget(1, '330100', 1, Decimal('100'))
    await budgets.set_budget(2, '330100', 1, Decimal('999'))
    assert await budgets.get_budget(2, budget.id) is None
    assert not await budgets.delete_budget(2, budget.id)
    assert (await budgets.get_budget(1, budget.id)).amount == 100
