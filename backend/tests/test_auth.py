import pytest
from fastapi import HTTPException
from app.core.token import AuthHandler


@pytest.mark.asyncio
async def test_missing_authorization_is_rejected():
    with pytest.raises(HTTPException) as exc:
        AuthHandler().auth_access_denpendency(None)
    assert exc.value.status_code == 401
