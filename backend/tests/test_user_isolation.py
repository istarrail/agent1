import pytest
from fastapi import HTTPException
from app.services.bills import BillsService


class Trips:
    async def get_trip(self, user_id, trip_id):
        return None


class Bills:
    async def get_trip_bills(self, trip_id):
        raise AssertionError("cross-user bill query must not reach repository")


@pytest.mark.asyncio
async def test_bill_query_checks_trip_ownership_first():
    service = BillsService(Bills(), Trips())
    with pytest.raises(HTTPException):
        await service.get_trip_bills(user_id=2, trip_id=99)
