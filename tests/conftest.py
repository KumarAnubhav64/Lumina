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


@pytest.fixture(autouse=True)
def _isolate_redis(monkeypatch):
    """Tests never touch real Upstash (or any network): force the in-memory
    backend even when .env has UPSTASH_REDIS_REST_URL/TOKEN set, and reset
    the singleton + retry-queue breaker state between tests."""
    from app.config import settings
    from services.cache import reset_cache
    from services.redis_backend import reset_redis
    from services.retry_queue import reset_queue_state

    monkeypatch.setattr(settings, "UPSTASH_REDIS_REST_URL", None)
    monkeypatch.setattr(settings, "UPSTASH_REDIS_REST_TOKEN", None)
    reset_redis()
    reset_cache()
    reset_queue_state()
    yield
    reset_redis()
    reset_cache()
    reset_queue_state()
