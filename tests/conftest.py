import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from models.base import Base

# Import models so they register on Base.metadata.
from models import academic  # noqa: F401
from models import bot  # noqa: F401
from models import activity  # noqa: F401
from models import calendar  # noqa: F401
from models import idea  # noqa: F401


@pytest.fixture()
def db():
    """Fresh in-memory SQLite session per test (models use portable column types)."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()
