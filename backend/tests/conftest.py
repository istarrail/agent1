import os
from pathlib import Path
import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

# Set before importing app modules; tests never use a real signing key.
os.environ['JWT_SECRET_KEY'] = 'tracord-test-key-only-32-bytes-minimum'
os.environ['MAIL_FROM'] = 'test@example.com'
os.environ['DB_PASSWORD'] = 'tracord-test-password-placeholder'


@pytest.fixture
async def db_session(tmp_path):
    from app.models import Base
    engine = create_async_engine('sqlite+aiosqlite:///' + (tmp_path / 'test.sqlite').as_posix())
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()
